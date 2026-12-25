#!/usr/bin/python3
"""管理签到专用的 VLESS 节点，控制台只能读取节点名称和运行状态。"""
import base64
import http.client
import ipaddress
import json
import os
import re
import socket
import socketserver
import subprocess
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import urllib3
from cryptography.fernet import Fernet

PORT = 18849
RUNTIME = Path(os.environ["RUNTIME_DIRECTORY"])
STATE = Path(os.environ["STATE_DIRECTORY"]) / "subscription.enc"
CIPHER = Fernet((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "proxy-key").read_bytes())
LIMIT = 2 * 1024 * 1024
SITE = "ltxlib.dpdns.org"


class ConfigError(Exception):
    pass


def public_address(host, port):
    ips = [ipaddress.ip_address(row[4][0]) for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ConfigError("订阅和节点须使用公网地址")
    return str(next((ip for ip in ips if ip.version == 4), ips[0]))


def download(url):
    target = urlsplit(url)
    host = target.hostname
    if (target.scheme != "https" or not host or target.username is not None or target.fragment
            or len(url) > 1800 or re.search(r"[\s\\\x00-\x1f]", url)):
        raise ConfigError("请输入有效的 HTTPS 订阅链接")
    port = target.port or 443
    address = public_address(host, port)
    path = target.path or "/"
    if target.query:
        path += "?" + target.query
    # 使用已检查的地址建立连接，并按订阅域名验证证书
    with urllib3.HTTPSConnectionPool(address, port, server_hostname=host, assert_hostname=host,
                                     cert_reqs="CERT_REQUIRED") as pool:
        with pool.urlopen("GET", path, headers={"Host": target.netloc, "User-Agent": "mihomo"},
                          timeout=urllib3.Timeout(connect=6, read=10), retries=False,
                          redirect=False, preload_content=False) as response:
            if response.status != 200:
                raise ConfigError(f"订阅返回 HTTP {response.status}，请检查链接")
            data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ConfigError("订阅内容超过 2 MB")
    if b"://" not in data:
        data = base64.urlsafe_b64decode(b"".join(data.split()) + b"===")
    nodes = []
    for line in data.decode("utf-8-sig").splitlines():
        if not line.startswith("vless://"):
            continue
        try:
            node = parse_node(line)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        if node:
            nodes.append(node)
        if len(nodes) > 512:
            raise ConfigError("订阅节点超过 512 个")
    if not nodes:
        raise ConfigError("订阅中没有可用的 VLESS 节点，需使用 WebSocket 和 TLS")
    return nodes


def parse_node(line):
    item = urlsplit(line)
    params = dict(parse_qsl(item.query))
    if (params.get("type") != "ws" or params.get("security") != "tls"
            or params.get("encryption", "none") != "none" or not item.hostname):
        return None
    host = params.get("host") or item.hostname
    sni = params.get("sni") or host
    path = params.get("path") or "/"
    if (not re.fullmatch(r"[\w.:-]+", host) or not re.fullmatch(r"[\w.:-]+", sni)
            or not path.startswith("/") or re.search(r"[\x00-\x1f]", path)):
        return None
    name = re.sub(r"[^\w\- &,.()·]", "", unquote(item.fragment)).strip()[:48]
    return {"name": name or "VLESS", "server": item.hostname, "port": item.port or 443,
            "id": str(uuid.UUID(item.username)), "path": path, "host": host, "sni": sni}


def start_node(node, port, address):
    config = {
        "log": {"loglevel": "none"},
        "inbounds": [{"listen": "127.0.0.1", "port": port, "protocol": "http"}],
        "outbounds": [
            {"tag": "deny", "protocol": "blackhole"},
            {"tag": "proxy", "protocol": "vless", "settings": {
                "address": address, "port": node["port"],
                "id": node["id"], "encryption": "none",
            }, "streamSettings": {
                "network": "ws", "security": "tls", "tlsSettings": {"serverName": node["sni"]},
                "wsSettings": {"host": node["host"], "path": node["path"]},
            }},
        ],
        "routing": {"rules": [{
            "domain": ["full:" + SITE, "full:challenges.cloudflare.com"], "port": "443",
            "outboundTag": "proxy",
        }]},
    }
    proc = subprocess.Popen(["/usr/local/libexec/ltxlib-xray", "run", "-c", "stdin:"],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with proc.stdin:
            proc.stdin.write(json.dumps(config).encode())
        for _ in range(40):
            time.sleep(0.05)
            if proc.poll() is not None:
                break
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return proc
            except OSError:
                pass
        raise ConfigError("无法启动代理，请检查服务和端口")
    except Exception:
        stop(proc)
        raise


def stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def probe(node, address):
    trial = start_node(node, PORT + 1, address)
    connection = http.client.HTTPSConnection("127.0.0.1", PORT + 1, timeout=10)
    try:
        connection.set_tunnel(SITE, 443)
        connection.connect()
    except (OSError, http.client.HTTPException):
        raise ConfigError("无法通过节点与原站建立 TLS 连接，请检查节点或稍后重试") from None
    finally:
        connection.close()
        stop(trial)


class Manager:
    def __init__(self):
        self.data = json.loads(CIPHER.decrypt(STATE.read_bytes())) if STATE.exists() else {}
        self.proc = None
        self.error = ""
        self.busy = False
        self.next_refresh = self.data.get("updated", 0) + 86400
        if self.data:
            node = self.current()
            self.data["address"] = public_address(node["server"], node["port"])
            self.proc = start_node(node, PORT, self.data["address"])
        self.bridge = subprocess.Popen([
            "/usr/bin/socat", f"UNIX-LISTEN:{RUNTIME}/browser.sock,fork,unlink-early,mode=0666",
            f"TCP4:127.0.0.1:{PORT}",
        ], stderr=subprocess.DEVNULL)

    def current(self):
        return self.data["nodes"][self.data["selected"]] if self.data else None

    def status(self):
        data = self.data
        return {"active": bool(self.proc and self.proc.poll() is None),
                "busy": self.busy, "error": self.error, "updated": data.get("updated"),
                "names": [node["name"] for node in data.get("nodes", [])],
                "selected": data.get("selected"), "checked": data.get("checked")}

    def submit(self, command):
        if self.busy:
            return {"error": "代理正在更新，请稍后重试"}
        self.busy = True
        self.error = ""
        threading.Thread(target=self.update, args=(command,), daemon=True).start()
        return self.status()

    def update(self, command):
        try:
            action = command["action"]
            if action == "select":
                index = command["index"]
                if (type(index) is not int or not 0 <= index < len(self.data["nodes"])
                        or command["updated"] != self.data["updated"]):
                    raise ConfigError("节点列表已更新，请重新选择")
                data = dict(self.data, selected=index)
            else:
                url = command["url"].strip() if action == "save" else self.data["url"]
                nodes = download(url)
                index = 0
                if action == "refresh":
                    name = self.current()["name"]
                    index = next((i for i, n in enumerate(nodes) if n["name"] == name), None)
                    if index is None:
                        raise ConfigError("订阅中找不到当前节点，请重新保存订阅")
                data = dict(url=url, nodes=nodes, selected=index, updated=int(time.time()))
            node = data["nodes"][data["selected"]]
            data["address"] = public_address(node["server"], node["port"])
            probe(node, data["address"])
            data["checked"] = int(time.time())
            temp = STATE.with_suffix(".tmp")
            temp.write_bytes(CIPHER.encrypt(json.dumps(data).encode()))
            previous = self.current()
            changed = node != previous or data["address"] != self.data.get("address")
            try:
                if changed:
                    stop(self.proc)
                    self.proc = start_node(node, PORT, data["address"])
                temp.replace(STATE)
                self.data = data
                self.next_refresh = data["updated"] + 86400
            except Exception:
                if changed:
                    stop(self.proc)
                    self.proc = start_node(previous, PORT, self.data["address"]) if previous else None
                raise
        except ConfigError as error:
            self.error = str(error)
        except Exception:
            self.error = "更新失败，请检查订阅链接、证书与服务状态"
        finally:
            if self.error and command.get("action") == "refresh":
                self.next_refresh = time.time() + 3600
            self.busy = False


class Control(socketserver.StreamRequestHandler):
    timeout = 2

    def handle(self):
        try:
            command = json.loads(self.rfile.readline(4096))
            action = command.get("action")
            if action == "status":
                result = manager.status()
            elif action in ("save", "refresh", "select"):
                result = manager.submit(command)
            else:
                return
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode())
        except (OSError, ValueError, AttributeError):
            return


class Server(socketserver.UnixStreamServer):
    def service_actions(self):
        if manager.bridge.poll() is not None or (not manager.busy and manager.proc and manager.proc.poll() is not None):
            raise SystemExit(1)
        if manager.data and not manager.busy and time.time() >= manager.next_refresh:
            manager.submit({"action": "refresh"})


if __name__ == "__main__":
    manager = Manager()
    control = RUNTIME / "control.sock"
    control.unlink(missing_ok=True)
    with Server(str(control), Control) as server:
        control.chmod(0o660)
        server.serve_forever()
