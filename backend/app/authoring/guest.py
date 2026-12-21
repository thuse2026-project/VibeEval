"""Executed only in the networkless OpenCode container, using the stdlib.

The only link out is the parent-managed, framed stdin/stdout pipe. The CLI
never inherits the pipe. Forward requests only to the host's fixed gateway.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import select
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SKILL = "vibeeval-question-authoring"
MODEL = "deepseek-flash"
MAX = 2 * 1024 * 1024
WRITE = threading.Lock()


def emit(**event):
    with WRITE:
        buf = memoryview(
            (
                json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode()
        )
        while buf:
            try:
                count = os.write(1, buf[:8192])
            except BlockingIOError:
                select.select([], [1], [], 3)
                continue
            if count <= 0:
                raise RuntimeError("broken pipe")
            buf = buf[count:]


def read():
    raw = sys.stdin.buffer.readline(MAX + 1)
    if not raw or len(raw) > MAX or not raw.endswith(b"\n"):
        raise RuntimeError("relay unavailable")
    return json.loads(raw)


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        if (
            self.path != "/v1/chat/completions"
            or not secrets.compare_digest(
                self.headers.get("authorization", ""), "Bearer " + self.server.token
            )
            or not 0 < length <= MAX
        ):
            self.send_error(403)
            return
        emit(event="model", payload=json.loads(self.rfile.read(length)))
        header = read()
        self.send_response(header["status"])
        self.send_header("Content-Type", header["mime"])
        self.end_headers()
        while True:
            part = read()
            if part.get("done"):
                break
            try:
                self.wfile.write(base64.b64decode(part["chunk"], validate=True))
                self.wfile.flush()
            except OSError:
                # Drain this reply even if OpenCode disconnects early.
                continue


def call_api(auth):
    token = base64.b64encode(("opencode:" + auth).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def api(path, body=None):
        request = urllib.request.Request(
            "http://127.0.0.1:4096/api/" + path,
            json.dumps(body).encode() if body is not None else None,
            {"Authorization": "Basic " + token, "Content-Type": "application/json"},
        )
        with opener.open(request, timeout=12) as response:
            return json.load(response)

    return api


def ready(api, proc):
    for _ in range(100):
        if proc.poll() is not None:
            raise RuntimeError("startup")
        try:
            info = api("info")
            if info["version"] != "2.5.1":
                raise ValueError("version")
            skills = [s for s in api("skill")["data"] if s["id"] == SKILL]
            if skills:
                break
        except urllib.error.URLError:
            pass
        time.sleep(0.25)
    else:
        raise RuntimeError("startup")
    path = Path("/job/.agents/skills") / SKILL / "SKILL.md"
    if (
        len(skills) != 1
        or Path(skills[0]["path"]) != path
        or skills[0]["content"].strip() != path.read_text().split("---", 2)[2].strip()
        or os.access(path, os.W_OK)
    ):
        raise ValueError("skill")
    emit(
        event="ready",
        version=info["version"],
        skill=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def messages(api, base):
    path = base + "/message?limit=20"
    url = path
    items = []
    for _ in range(50):
        page = api(url)
        if not page["data"]:
            break
        items.extend(page["data"])
        cursor = (page.get("cursor") or {}).get("next")
        if not cursor or any(m["type"] == "user" for m in items):
            break
        url = path + "&cursor=" + urllib.parse.quote(cursor, safe="")
    return items


def turn(api, job):
    selected = job.get("model", MODEL)
    variant = job.get("variant", "none")
    if selected in (MODEL, "deepseek-v4-pro") and variant in (
        "none",
        "low",
        "high",
        "max",
    ):
        model = dict(providerID="deepseek", id=selected, variant=variant)
    elif selected == "gemini-helium" and variant in ("minimal", "low", "medium"):
        # This custom provider has no native OpenCode variants. The host sets
        # reasoning_effort after validating both the job and the request.
        model = dict(providerID="aihubmix", id=selected)
    else:
        raise ValueError("unexpected model or effort")
    sid = job.get("session")
    if not sid:
        sid = api("session", dict(title="VibeEval", agent="build", model=model))[
            "data"
        ]["id"]
    if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", sid):
        raise ValueError("session")
    base = "session/" + sid
    if api(base)["data"]["id"] != sid:
        raise ValueError("session")
    emit(event="session", session=sid)
    prefix = "[vibe-turn:" + job["key"] + "]"
    history = messages(api, base)

    def pending(items):
        return next((m for m in items if m["type"] == "user"), None)

    previous = pending(history)

    def matches(message):
        # Only a platform prefix at the beginning of a user part is a turn ID.
        # Quoting an earlier marker in a later prompt must not replay that turn.
        if not message or message.get("type") != "user":
            return False
        return message.get("text", "").startswith(prefix + "\n")

    if job["recover"] and (not history or history[0]["type"] != "idle"):
        # A fresh process cannot still be streaming the old completion.
        # Leave the recorded messages intact and require an explicit new turn.
        emit(event="error", code="INTERRUPTED")
        return
    if not matches(previous):
        if job["recover"] or (history and history[0]["type"] != "idle"):
            emit(event="error", code="INTERRUPTED")
            return
        api(base + "/prompt", dict(text=prefix + "\n" + job["prompt"]))
    seen = set()
    while True:
        time.sleep(0.6)
        items = messages(api, base)
        if not matches(pending(items)):
            continue
        tools = []
        answer = ""
        for msg in items:
            if msg["type"] == "user":
                break
            if msg["type"] != "assistant":
                continue
            if (
                msg["model"]["id"] != selected
                or msg["model"].get("providerID", model["providerID"])
                != model["providerID"]
            ):
                raise ValueError("unexpected model")
            for part in reversed(msg["content"]):
                if part["type"] == "text" and not answer:
                    answer = part["text"].strip()
                if part["type"] != "tool":
                    continue
                state = part["state"]
                name = part["name"]
                if name not in ("read", "glob", "grep", "skill"):
                    raise ValueError("unexpected tool")
                if state["status"] != "completed":
                    continue
                payload = state["input"]
                target = payload.get("id" if name == "skill" else "path", "")
                if (name, target) not in seen:
                    emit(event="tool", tool=name, target=target)
                    seen.add((name, target))
                tools.append([name, target])
        if items[0]["type"] != "idle":
            continue
        if items[0]["outcome"] != "succeeded" or not answer:
            emit(
                event="error", code="INTERRUPTED" if job["recover"] else "NO_COMPLETION"
            )
            return
        emit(event="result", text=answer, tools=tools)
        return


def main():
    job = read()
    relay = HTTPServer(("127.0.0.1", 4097), Relay)
    relay.token = secrets.token_hex(32)
    password = secrets.token_hex(32)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    env = dict(
        os.environ,
        HOME="/state/home",
        DEEPSEEK_API_KEY=relay.token,
        VIBE_LOCAL_TOKEN=relay.token,
        OPENCODE_PASSWORD=password,
        OPENCODE_DISABLE_AUTOUPDATE="1",
    )
    with subprocess.Popen(
        ["/usr/bin/opencode", "serve", "--hostname", "127.0.0.1", "--port", "4096"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            api = call_api(password)
            ready(api, proc)
            turn(api, job)
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        emit(event="error", code="GUEST_" + type(exc).__name__.upper())
