"""Offline Linux smoke test. Requires a private local Docker daemon on this host.

The test image contains Python 3.12 and the pinned Linux CLI. No model key, host
configuration, database, Docker socket or networking is passed to the containers.
"""

import argparse
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

SKILL = "vibeeval-question-authoring"
PYTHON = "/usr/bin/python3.12"


def serve():
    assert os.getuid() == 1000
    token = secrets.token_urlsafe(32)
    os.umask(0o077)
    Path("/tmp/password").write_text(token)
    os.environ.update(OPENCODE_PASSWORD=token, OPENCODE_DISABLE_AUTOUPDATE="1")
    os.execv(
        "/usr/bin/opencode",
        ["opencode", "serve", "--hostname", "127.0.0.1", "--port", "55845"],
    )


def probe(action, value):
    password = Path("/tmp/password").read_text()
    token = base64.b64encode(("opencode:" + password).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def api(path, body=None, *, auth=True, expected=200):
        request = urllib.request.Request(
            "http://127.0.0.1:55845/api/" + path,
            json.dumps(body).encode() if body else None,
            {"Content-Type": "application/json"},
        )
        if auth:
            request.add_header("Authorization", "Basic " + token)
        try:
            with opener.open(request, timeout=4) as response:
                assert expected == 200
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code != expected:
                raise

    for _ in range(40):
        try:
            if api("info")["version"] == "2.5.1" and any(
                s["id"] == SKILL for s in api("skill")["data"]
            ):
                break
        except urllib.error.URLError:
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError("service or Skill unavailable")
    api("info", auth=False, expected=401)
    skills = api("skill")["data"]
    assert {s["id"] for s in skills} <= {"opencode", "browser", "report", SKILL}
    if action == "create":
        print("Skill inventory", sorted(s["id"] for s in skills), file=sys.stderr)
    skills = [s for s in skills if s["id"] == SKILL]
    assert len(skills) == 1
    path = Path("/job/.agents/skills") / SKILL / "SKILL.md"
    assert Path(skills[0]["path"]) == path
    assert skills[0]["content"].strip() == path.read_text().split("---", 2)[2].strip()
    assert not os.access(path, os.W_OK)
    if action == "create":
        model = dict(providerID="deepseek", id="deepseek-flash", variant="none")
        item = api("session", dict(title=value, agent="build", model=model))["data"]
        print(item["id"])
    elif action in ("offline", "recover"):
        base = "session/" + value
        if action == "offline":
            api(base + "/prompt", {"text": "offline restart check"})
        for _ in range(25):
            records = api(base + "/message")["data"]
            if records and records[0]["type"] == "idle":
                break
            time.sleep(0.3)
        assert sum(m["type"] == "user" for m in records) == 1
        assert records[0]["type"] == "idle" and records[0]["outcome"] == "failed", [
            (m["type"], m.get("outcome")) for m in records
        ]
        print(records[0]["id"], records[0]["outcome"])
    elif action == "other":
        api("session/" + value, expected=404)
    else:
        print(api("session/" + value)["data"]["title"])


def run(image):
    from check_opencode import EXPECTED, FILES, fingerprint

    def docker(*args, script=None):
        output = subprocess.run(
            ["docker", *args],
            check=True,
            input=script,
            stdout=subprocess.PIPE,
            text=True,
            timeout=60,
        )
        return output.stdout.strip()

    source = Path(__file__).read_text()
    with tempfile.TemporaryDirectory(prefix="phase0-oc-") as temp:
        base = Path(temp)
        job = base / "job"
        local = job / ".agents/skills" / SKILL
        for name in FILES:
            target = local / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((EXPECTED / name).read_bytes().replace(b"\r\n", b"\n"))
        assert fingerprint(local) == fingerprint(EXPECTED)
        policy = [
            dict(action="*", resource="*", effect="deny"),
            dict(action="read", resource="*", effect="allow"),
            dict(action="read", resource="*opencode.json", effect="deny"),
            dict(action="external_directory", resource="*", effect="deny"),
            dict(action="skill", resource="*", effect="deny"),
            dict(action="skill", resource=SKILL, effect="allow"),
        ]
        (job / "opencode.json").write_text(json.dumps({"permissions": policy}))
        names = ["phase0-" + uuid4().hex for _ in range(2)]
        active = set()

        def start(name):
            home = base / name
            if not home.exists():
                home.mkdir(mode=0o700)
                if os.getuid() != 1000:
                    os.chown(home, 1000, 1000)
            docker(
                "run",
                "-d",
                "--name",
                name,
                "--runtime=runsc",
                "--network=none",
                "--read-only",
                "--user=1000:1000",
                "--security-opt=no-new-privileges",
                "--cap-drop=ALL",
                "--memory=1g",
                "--pids-limit=256",
                "--cpus=2",
                "--tmpfs=/tmp:rw,mode=1777,size=128m",
                "-e",
                "HOME=/state",
                "--mount",
                f"type=bind,src={job},dst=/job,readonly",
                "--mount",
                f"type=bind,src={home},dst=/state",
                "-w",
                "/job",
                image,
                PYTHON,
                "-B",
                "-c",
                source,
                "serve",
            )
            active.add(name)

        def call(name, action, value):
            return docker(
                "exec", "-i", name, PYTHON, "-B", "-", action, value, script=source
            )

        def remove(name):
            docker("rm", "-f", name)
            active.remove(name)

        try:
            a, b = names
            start(a)
            start(b)
            ids = [call(n, "create", n) for n in names]
            assert len(set(ids)) == 2 and all(re.fullmatch(r"[\w-]+", i) for i in ids)
            for n, own, other in zip(names, ids, reversed(ids), strict=True):
                assert call(n, "own", own) == n
                call(n, "other", other)
            print(
                "Two isolated sessions, exact Skill, unauthenticated 401, cross-store 404",
                flush=True,
            )
            failed = call(a, "offline", ids[0])
            remove(a)
            start(a)
            assert call(a, "own", ids[0]) == a
            assert call(a, "recover", ids[0]) == failed
            call(a, "other", ids[1])
            assert call(b, "own", ids[1]) == b
            print(
                "After replacement: same offline terminal event",
                failed.split()[-1],
                "without model access",
            )
        finally:
            for name in list(active):
                remove(name)


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        serve()
    elif sys.argv[1:2] in (["own"], ["other"], ["create"], ["offline"], ["recover"]):
        probe(*sys.argv[1:])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--image", required=True)
        args = parser.parse_args()
        if (
            not __debug__
            or not shutil.which("docker")
            or os.getenv("VIBEEVAL_PHASE0_LIVE") != "1"
            or not os.getenv("DOCKER_HOST", "").startswith("unix:///")
            or not re.fullmatch("sha256:[0-9a-f]{64}", args.image)
        ):
            sys.exit(
                "requires a private local Docker engine, an immutable image and enabled assertions"
            )
        run(args.image)
