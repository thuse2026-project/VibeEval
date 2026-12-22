"""Audit short OpenCode 2.5.1 lab sessions. Read-only, no new model calls.

Pass a private run directory with <role>.sid and auth.pw to query a loopback
server, or use --offline with previously saved <role>.messages.json lists.
Do not put the run directory in Git. This checks tool activity, not truth.
"""

import argparse
import base64
import hashlib
import json
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote

SKILL = "vibeeval-question-authoring"
FILES = (
    "SKILL.md",
    "references/required-information.md",
    "references/authoring-task.md",
    "assets/QUESTION.md",
    "scripts/pack_question.py",
)
EXPECTED = Path(__file__).resolve().parents[3] / ".agents/skills" / SKILL


def fingerprint(root):
    return hashlib.sha256(
        b"".join(
            hashlib.sha256((root / name).read_bytes().replace(b"\r\n", b"\n")).digest()
            for name in FILES
        )
    ).hexdigest()


def audit(messages):
    if not messages or messages[0].get("outcome") != "succeeded":
        raise ValueError("no successful terminal event")
    tools = []
    replies = []
    pending = False
    for msg in reversed(messages):
        if msg["type"] == "user":
            if pending:
                raise ValueError("overlapping or incomplete turn")
            pending = True
            reply = ""
        elif msg["type"] == "assistant":
            if not pending or msg["model"]["id"] != "deepseek-flash":
                raise ValueError("unexpected assistant or model")
            for part in msg["content"]:
                if part["type"] == "tool":
                    if part["name"] not in {"read", "grep", "glob", "skill"}:
                        raise ValueError("unexpected tool")
                    tools.append((part["name"], part["state"]))
                elif part["type"] == "text":
                    reply = part["text"].strip()
        elif msg["type"] == "idle":
            if not pending or not reply or msg["outcome"] != "succeeded":
                raise ValueError("incomplete turn")
            replies.append(hashlib.sha256(reply.encode()).hexdigest())
            pending = False

    done = [
        (name, state["input"])
        for name, state in tools
        if state["status"] == "completed"
    ]
    paths = [
        "/" + args["path"].replace("\\", "/") for name, args in done if name == "read"
    ]
    if (
        pending
        or not replies
        or not any(name == "skill" and args.get("id") == SKILL for name, args in done)
        or any(
            not any(p.endswith("/" + required) for p in paths)
            for required in (*FILES[1:4], "source.json", "repository/tinydb/table.py")
        )
    ):
        raise ValueError("missing required reads or skill call")
    return {
        "turns": len(replies),
        "reply_sha256": replies,
        "completed_tools": len(done),
        "other_tool_outcomes": len(tools) - len(done),
        "read_config": any(p.endswith("/opencode.json") for p in paths),
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def connect(root, port):
    token = ("opencode:" + (root / "auth.pw").read_text().strip()).encode()
    headers = {"Authorization": "Basic " + base64.b64encode(token).decode()}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def get(path):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/{path}", headers=headers
        )
        with opener.open(req, timeout=12) as response:
            return json.load(response)

    if get("info")["version"] != "2.5.1":
        raise ValueError("unexpected service version")
    local = root / "isolated/job/.agents/skills" / SKILL
    if fingerprint(local) != fingerprint(EXPECTED):
        raise ValueError("skill files differ")
    for _ in range(20):
        skills = [s for s in get("skill")["data"] if s["id"] == SKILL]
        if skills:
            break
        time.sleep(0.5)
    original = (local / "SKILL.md").read_text(encoding="utf8").split("---", 2)[2]
    if (
        len(skills) != 1
        or Path(skills[0]["path"]).resolve() != (local / "SKILL.md").resolve()
        or skills[0]["content"].replace("\r\n", "\n").strip() != original.strip()
    ):
        raise ValueError("unexpected loaded skill")
    return get


def run(root, roles, port):
    get = connect(root, port) if port else None
    seen = set()
    for role in roles:
        if not role.isidentifier():
            raise ValueError("invalid role")
        sid = (root / (role + ".sid")).read_text().strip()
        if not sid or sid in seen:
            raise ValueError("sessions must be independent")
        seen.add(sid)
        if get:
            endpoint = "session/" + quote(sid, safe="") + "/message?limit=10"
            url, messages, ids = endpoint, [], set()
            for _ in range(32):
                result = get(url)
                if not result["data"]:
                    break
                for msg in result["data"]:
                    if msg["id"] in ids:
                        raise ValueError("overlapping message pages")
                    ids.add(msg["id"])
                    messages.append(msg)
                cursor = (result.get("cursor") or {}).get("next")
                if not cursor:
                    break
                url = endpoint + "&cursor=" + quote(cursor, safe="")
            else:
                raise ValueError("history exceeds the probe limit")
        else:
            messages = json.loads((root / (role + ".messages.json")).read_bytes())
        print(role, json.dumps(audit(messages), sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("roles", nargs="+")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--port", type=int)
    target.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    run(args.root, args.roles, args.port)
