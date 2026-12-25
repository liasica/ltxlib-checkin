#!/usr/bin/python3
import base64
import gzip
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from pathlib import Path

import requests
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ORIGIN = "https://ltxlib.dpdns.org"
PROTOCOL = "ltx-api-response-v1"
ACCOUNT = Path("/etc/ltxlib-checkin.account")
DATABASE = "/var/lib/ltxlib-checkin/history.sqlite3"


def decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class LoginRequired(RuntimeError):
    pass


class Client:
    def __init__(self, cookie):
        self.http = requests.Session()
        self.http.trust_env = False
        self.http.proxies = {"https": "http://127.0.0.1:18849"}
        self.http.headers.update({
            "User-Agent": "LTXLibCheckin/1.0 (personal client)",
            "Referer": ORIGIN + "/",
            "Origin": ORIGIN,
            "Accept": "application/json",
        })
        self.tokens = {}
        for item in cookie.split(";"):
            name, sep, value = item.strip().partition("=")
            if not sep or name not in ("ltx_u", "ltx_pass") or not re.fullmatch(r"[a-zA-Z0-9_.=-]+", value):
                raise LoginRequired("登录凭据格式错误")
            self.tokens[name] = value
        if set(self.tokens) != {"ltx_u", "ltx_pass"}:
            raise LoginRequired("登录凭据不完整")
        self.original = self.tokens.copy()
        for name, value in self.tokens.items():
            self.http.cookies.set(name, value, domain="ltxlib.dpdns.org", path="/", secure=True)

    def expiry(self):
        match = re.fullmatch(r"[^.]+\.(\d{13})\.[^.]+", self.tokens["ltx_pass"])
        return int(match[1]) // 1000 if match else None

    def save_changes(self):
        if self.tokens == self.original:
            return
        pending = Path(os.environ["RUNTIME_DIRECTORY"]) / "session"
        with pending.open("x") as output:
            output.write("; ".join(f"{k}={v}" for k, v in self.tokens.items()))

    def request(self, method, path, **kwargs):
        response = self.http.request(method, ORIGIN + path, allow_redirects=False,
                                     timeout=(8, 20), **kwargs)
        if response.status_code != 200:
            if response.status_code == 403 and "application/json" in response.headers.get("Content-Type", ""):
                if response.json().get("reason") == "verify":
                    raise LoginRequired("网站要求重新完成人机验证")
            if response.status_code == 401:
                raise LoginRequired("登录状态已失效")
            raise RuntimeError(f"`{path}` 返回 HTTP {response.status_code}")
        for item in response.cookies:
            if item.name in self.tokens and item.value:
                self.tokens[item.name] = item.value
        return response.json()

    def connect(self):
        private = ec.generate_private_key(ec.SECP256R1())
        public = private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        session = self.request("POST", "/api/crypto/session", json={
            "v": 1, "publicKey": base64.urlsafe_b64encode(public).decode().rstrip("=")
        })
        if session["v"] != 1 or not session["sid"] or session["expiresAt"] <= time.time() * 1000:
            raise ValueError("安全会话无效")
        self.sid = session["sid"]
        peer = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), decode(session["publicKey"])
        )
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=decode(session["salt"]),
                   info=f"{PROTOCOL}:{self.sid}".encode()).derive(private.exchange(ec.ECDH(), peer))
        self.cipher = AESGCM(key)

    def api(self, method, path):
        request_id = secrets.token_urlsafe(16)
        result = self.request(method, path, json={} if method == "POST" else None,
                              headers={"X-LTX-Session": self.sid, "X-LTX-Request": request_id})
        encoding = result["encoding"]
        if (result["v"] != 1 or result["sid"] != self.sid or result["rid"] != request_id
                or encoding not in ("identity", "gzip")):
            raise ValueError("响应与请求不匹配")
        aad = json.dumps([PROTOCOL, self.sid, request_id, method, path, 200, encoding],
                         separators=(",", ":")).encode()
        data = self.cipher.decrypt(decode(result["iv"]), decode(result["body"]), aad)
        return json.loads(gzip.decompress(data) if encoding == "gzip" else data)

    def status(self):
        profile = self.api("GET", "/api/auth/me")
        if profile.get("authenticated") is not True:
            raise LoginRequired("未登录，需更新网站会话")
        state = profile["contribution"]
        if type(state.get("checkedInToday")) is not bool:
            raise RuntimeError("网站未返回今日签到状态")
        return profile["userId"], state


def verify_account(user, bind=False):
    if not user:
        raise LoginRequired("账号标识缺失")
    digest = hashlib.sha256(str(user).encode()).hexdigest()
    if bind:
        with ACCOUNT.open("x") as output:
            output.write(digest)
        ACCOUNT.chmod(0o644)
    if ACCOUNT.read_text().strip() != digest:
        raise LoginRequired("登录会话与绑定账号不符")


def check(client, mode):
    client.connect()
    user, before = client.status()
    verify_account(user, bind=mode == "--bind")
    if before["checkedInToday"]:
        return "already", before, None, "今日已签到，未重复提交"
    if mode != "--run":
        return "pending", before, None, "今日未签到"
    result = client.api("POST", "/api/auth/checkin")
    current, after = client.status()
    if user != current or not after["checkedInToday"]:
        raise RuntimeError("提交后未确认签到成功")
    if result.get("alreadyCheckedIn"):
        return "already", after, None, "网站确认今日已签到"
    return "success", after, int(after["score"]) - int(before["score"]), "自动签到成功"


def record(result, state, delta, message, expiry):
    with sqlite3.connect(DATABASE) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, created INTEGER NOT NULL, result TEXT NOT NULL,
            score INTEGER, delta INTEGER, total INTEGER, message TEXT NOT NULL, expiry INTEGER
        )""")
        db.execute("""INSERT INTO runs (created, result, score, delta, total, message, expiry)
                      VALUES (unixepoch(), ?, ?, ?, ?, ?, ?)""",
                   (result, state.get("score"), delta, state.get("checkins"), message, expiry))


def main(mode):
    code, expiry = 0, None
    result, state, delta = "error", {}, None
    try:
        if mode == "--run":
            cookie = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "session").read_text()
        else:
            cookie = sys.stdin.read(8192)
        client = Client(cookie.strip())
        expiry = client.expiry()
        result, state, delta, message = check(client, mode)
        if mode == "--run":
            client.save_changes()
            expiry = client.expiry()
    except LoginRequired as error:
        code, message = 77, str(error)
    except RuntimeError as error:
        code, message = 1, str(error)
    except requests.exceptions.ProxyError:
        code, message = 1, "VLESS 代理不可用，请检查代理订阅"
    except requests.RequestException as error:
        code, message = 1, f"请求失败，{type(error).__name__}"
    except (KeyError, TypeError, ValueError, AttributeError, OSError, InvalidTag):
        code, message = 1, "网站响应或会话数据无效"
    if mode == "--run":
        record(result, state, delta, message, expiry)
    print(message + (f"，贡献值 {int(state['score'])}" if state else ""))
    return code


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("--run", "--status", "--bind"):
        sys.exit("请选择运行模式")
    sys.exit(main(sys.argv[1]))
