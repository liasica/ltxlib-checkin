#!/usr/bin/python3
"""在隔离浏览器中检查站点会话，等待网站自行完成验证。"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

STATUS = Path("/var/lib/ltxlib-renew/status.json")
HISTORY = "file:/var/lib/ltxlib-checkin/history.sqlite3?mode=ro"
VISIT = [
    "/usr/bin/docker", "run", "--rm", "--init", "--pull=never",
    "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "--log-driver=none",
    "--network=none",
    "--mount", "type=bind,src=/run/ltxlib-proxy/browser.sock,dst=/run/ltx-egress.sock,readonly",
    "--env", "AGENT_BROWSER_PROXY=http://127.0.0.1:18849",
    "--memory=1400m", "--pids-limit=256", "--shm-size=384m",
    "--tmpfs", "/home/ltx:uid=32177,gid=32177,mode=0700,size=192m",
    "--tmpfs", "/tmp:rw,nosuid,nodev,size=300m",
    "--env", "AGENT_BROWSER_ALLOWED_DOMAINS=ltxlib.dpdns.org,challenges.cloudflare.com",
    "-i", "local/ltxlib-session:2",
]


def report(result, message, expiry):
    info = {"time": int(time.time()), "result": result, "message": message, "expiry": expiry}
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps(info, ensure_ascii=False))
    temp.chmod(0o644)
    temp.replace(STATUS)
    print(message, flush=True)


def expires(values):
    match = re.fullmatch(r"[^.]+\.(\d{13})\.[^.]+", values["ltx_pass"])
    if not match:
        raise ValueError()
    return int(match[1]) // 1000


def last_failed():
    with sqlite3.connect(HISTORY, uri=True) as db:
        last = db.execute("SELECT created, result FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return last and last[1] == "error" and time.time() - last[0] < 86400


def renew():
    path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "session"
    existing = dict(pair.strip().split("=", 1) for pair in path.read_text().strip().split(";"))
    expiry, now = expires(existing), int(time.time())
    failed = last_failed()
    if expiry > now + 86400 and not failed:
        report("valid", "会话有效，到期前 24 小时内自动检查续期", expiry)
        return 0
    session = {"ltx_u": existing["ltx_u"]}
    if expiry > now:
        session["ltx_pass"] = existing["ltx_pass"]
    response = subprocess.run(VISIT, input=json.dumps(session), text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=150, check=True)
    updated = json.loads(response.stdout)
    if updated == "interaction":
        report("interaction", "网站未自动完成验证，现有会话已保留", expiry)
        return 0 if expiry > now and not failed else 77
    if not isinstance(updated, dict) or set(updated) != {"ltx_u", "ltx_pass"}:
        report("error", "浏览器未取得完整会话，现有会话已保留", expiry)
        return 1
    if not all(re.fullmatch(r"[A-Za-z0-9_.=-]+", value) for value in updated.values()):
        raise ValueError()
    new_expiry = expires(updated)
    if new_expiry <= expiry or new_expiry <= time.time():
        report("pending", "网站未延长有效期，等待下次检查", expiry)
        return 0
    data = "; ".join(f"{k}={v}" for k, v in updated.items())
    mode = "--catch-up" if failed else "--rotate-only"
    saved = subprocess.run(["/usr/local/sbin/ltxlib-import", mode], input=data, text=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=240)
    if saved.returncode:
        report("error", "会话更新或签到复查未完成，请检查服务日志", expiry)
        return 1
    report("renewed", "网站会话已自动续期", new_expiry)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(renew())
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError, sqlite3.Error):
        report("error", "会话检查失败，请检查浏览器和网络状态", None)
        sys.exit(1)
