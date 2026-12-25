"""使用站点登录态访问资源库，只接收资源库自己下发的会话。"""
import json
import re
import subprocess
import sys
import time

HOST = "ltxlib.dpdns.org"
URL = "https://" + HOST + "/"


def browser(*args, data=None):
    result = subprocess.run(
        ["agent-browser", *args], input=data, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=35,
    )
    return result.stdout


def visit(session):
    browser("open", URL)
    if browser("get", "url").strip() != URL:
        raise RuntimeError()
    if session:
        commands = [
            ["cookies", "set", name, value, "--url", URL, "--httpOnly", "--secure", "--sameSite", "Lax"]
            for name, value in session.items() if name in ("ltx_u", "ltx_pass")
        ]
        browser("batch", "--bail", data=json.dumps(commands))
    snapshot = browser("snapshot", "-i")
    enter = re.search(r'button "(?:I am 18\+ · Enter|已满 18 岁，同意进入)" .*?ref=(e\d+)', snapshot)
    if enter:
        browser("click", "@" + enter[1])
    elif session:
        browser("reload")
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        state = browser("eval", """JSON.stringify({
          ready: performance.getEntriesByType('resource').some(r =>
            [location.origin + '/api/auth/me', location.origin + '/api/items'].includes(r.name.split('?')[0])
            && r.responseStatus === 200),
          failed: Array.from(document.querySelectorAll('button')).some(b =>
            ['Retry', '重试'].includes(b.innerText.trim()) && !b.disabled)
        })""")
        status = json.loads(state)
        if isinstance(status, str):
            status = json.loads(status)
        if status["failed"]:
            return "interaction"
        if status["ready"]:
            if not session:
                return "ready"
            cookies = json.loads(browser("cookies", "get", "--json"))["data"]["cookies"]
            received = {
                c["name"]: c["value"] for c in cookies
                if c["name"] in ("ltx_pass", "ltx_u") and c["domain"] == HOST
                and c["path"] == "/" and c["secure"] and c["httpOnly"]
            }
            if set(received) == {"ltx_u", "ltx_pass"}:
                return received
        time.sleep(2)
    return "interaction"


if __name__ == "__main__":
    tunnel = subprocess.Popen([
        "socat", "TCP4-LISTEN:18849,bind=127.0.0.1,reuseaddr,fork", "UNIX-CONNECT:/run/ltx-egress.sock",
    ], stderr=subprocess.DEVNULL)
    try:
        print(json.dumps(visit(json.load(sys.stdin))))
    except (ValueError, KeyError, RuntimeError, TypeError, OSError, subprocess.SubprocessError):
        print(json.dumps("unavailable"))
    finally:
        tunnel.terminate()
        subprocess.run(["agent-browser", "close"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
