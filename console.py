import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

AUTH_DB = Path(os.environ["STATE_DIRECTORY"]) / "account.sqlite3"


def initialize():
    password = sys.stdin.readline(1024).rstrip("\r\n")
    if not 12 <= len(password) <= 128 or not password.strip():
        sys.exit("密码长度应为 12 至 128 个字符")
    with sqlite3.connect(AUTH_DB) as db:
        db.execute("""CREATE TABLE account (
            id INTEGER PRIMARY KEY CHECK (id = 1), verifier TEXT NOT NULL, version INTEGER NOT NULL
        )""")
        db.execute("INSERT INTO account VALUES (1, ?, 1)", (generate_password_hash(password),))


if __name__ == "__main__" and sys.argv[1:] == ["--init-password"]:
    initialize()
    sys.exit(0)


def account():
    with sqlite3.connect(AUTH_DB) as db:
        return db.execute("SELECT verifier, version FROM account WHERE id = 1").fetchone()


def start_session(version):
    session.clear()
    session.permanent = True
    session["version"] = version


app = Flask(__name__, static_folder=None)
config = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "console").read_text())
app.config.update(
    SECRET_KEY=config["key"],
    SESSION_COOKIE_NAME="__Host-ltx",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Strict",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=2048,
    TRUSTED_HOSTS=[config["domain"]],
)


@app.before_request
def authorize():
    if request.method != "GET" and request.headers.get("Origin") != "https://" + config["domain"]:
        abort(403)
    if request.endpoint != "login":
        version = session.get("version")
        if not version or version != account()[1]:
            session.clear()
            abort(401)


@app.post("/api/login")
def login():
    body = request.get_json()
    password = body.get("password") if isinstance(body, dict) else None
    verifier, version = account()
    if not isinstance(password, str) or len(password) > 128 or not check_password_hash(verifier, password):
        abort(401)
    start_session(version)
    return "", 204


@app.post("/api/password")
def change_password():
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400)
    current, new = body.get("current"), body.get("new")
    if not isinstance(new, str) or not 12 <= len(new) <= 128 or not new.strip():
        return jsonify(error="新密码应为 12 至 128 个字符"), 400
    verifier, version = account()
    if version != session["version"]:
        abort(401)
    if not isinstance(current, str) or not check_password_hash(verifier, current):
        return jsonify(error="当前密码不正确"), 403
    if new == current:
        return jsonify(error="新密码不能与当前密码相同"), 400
    updated = generate_password_hash(new)
    with sqlite3.connect(AUTH_DB) as db:
        change = db.execute(
            "UPDATE account SET verifier = ?, version = version + 1 WHERE id = 1 AND version = ?",
            (updated, version),
        )
        if change.rowcount != 1:
            abort(401)
    start_session(version + 1)
    return "", 204


@app.post("/api/logout")
def logout():
    session.clear()
    return "", 204


def proxy_command(command):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect("/run/ltxlib-proxy/control.sock")
        client.sendall(json.dumps(command, ensure_ascii=False).encode() + b"\n")
        with client.makefile("rb") as output:
            return json.load(output)


@app.route("/api/proxy", methods=["GET", "POST"])
def manage_proxy():
    command = {"action": "status"}
    if request.method == "POST":
        command = request.get_json()
        if not isinstance(command, dict) or command.get("action") not in ("save", "select", "refresh"):
            abort(400)
        if command["action"] == "save" and not isinstance(command.get("url"), str):
            abort(400)
    try:
        result = proxy_command(command)
    except (ValueError, OSError):
        return jsonify(error="代理服务未启动或连接超时"), 503
    return jsonify(result), 200 if "active" in result else 409


def next_run(unit="ltxlib-checkin.timer"):
    try:
        output = subprocess.check_output([
            "systemctl", "show", unit, "--timestamp=unix",
            "-p", "NextElapseUSecRealtime", "-p", "ActiveState",
        ], text=True, timeout=3)
        timer = dict(line.split("=", 1) for line in output.splitlines())
        if timer["ActiveState"] == "active":
            return int(timer["NextElapseUSecRealtime"].removeprefix("@"))
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


@app.get("/api/history")
def history():
    database = Path("/var/lib/ltxlib-checkin/history.sqlite3")
    data = []
    if database.exists():
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT created, result, score, delta, total, message, expiry FROM runs ORDER BY id DESC")
            data = [dict(row) for row in rows]
    try:
        renewal = json.loads(Path("/var/lib/ltxlib-renew/status.json").read_text())
        renewal["next"] = next_run("ltxlib-renew.timer")
    except (OSError, ValueError, TypeError):
        renewal = None
    try:
        proxy = proxy_command({"action": "status"})
        proxy = {key: proxy[key] for key in ("active", "busy", "error", "updated")}
    except (ValueError, OSError, KeyError):
        proxy = None
    return jsonify(records=data, now=int(time.time()), next=next_run(), renewal=renewal, proxy=proxy)
