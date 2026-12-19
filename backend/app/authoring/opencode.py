"""Isolated OpenCode 2.5.1 driver. Only run on the trusted worker host.

The input tree is copied into a private read-only volume, never a checkout.
Session state has its own labeled volume. No outbound network, host paths,
secrets or docker socket are mounted into the guest.
"""

import base64
import hashlib
import io
import json
import re
import socket
import struct
import tarfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import docker
import httpx

from app.authoring.skill import skill_digest, skill_files
from app.exam_flow.types import digest

NAME = "vibeeval-question-authoring"
MODEL = "deepseek-flash"
MODELS = {MODEL: "DeepSeek Flash", "deepseek-v4-pro": "DeepSeek Pro"}
EFFORTS = {"none": "none", "low": "low", "medium": "high", "high": "high", "max": "max"}
GUEST = Path(__file__).with_name("guest.py")
LIMIT = 2 * 1024 * 1024


class RunError(Exception):
    """Stable failure codes only, never attach raw upstream diagnostics."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def effort_suffix(record):
    effort = record.get("effort", "none")
    if effort == "none" or effort not in EFFORTS:
        return ""
    if effort == "medium":
        return " · 思考 medium（按 high 执行）"
    return " · 思考 " + effort


def effort_options(payload, effort):
    """Only the worker can select the upstream thinking mode.

    The native OpenCode variant governs tool-history serialization. At the
    DeepSeek boundary preserve the requested alias (medium maps to high).
    Never log, extract or persist reasoning text in a job or its receipts.
    """
    if effort not in EFFORTS:
        raise RunError("MODEL_CONFIGURATION")
    request = dict(payload)
    request.pop("reasoning_effort", None)
    if effort == "none":
        request["thinking"] = {"type": "disabled"}
    else:
        request["thinking"] = {"type": "enabled"}
        request["reasoning_effort"] = effort
        messages = request.get("messages")
        if not isinstance(messages, list) or any(
            not isinstance(m, dict) for m in messages
        ):
            raise RunError("MODEL_PROTOCOL")
        if request.get("tools") and any(
            m.get("role") == "assistant"
            and not isinstance(m.get("reasoning_content"), str)
            for m in messages
        ):
            raise RunError("MODEL_PROTOCOL")
    return request


def policy(model=MODEL):
    if model not in MODELS:
        raise RunError("MODEL_CONFIGURATION")
    return {
        "permissions": [
            dict(action="*", resource="*", effect="deny"),
            *[
                dict(action=tool, resource="*", effect="allow")
                for tool in ("read", "grep", "glob")
            ],
            dict(action="read", resource="*opencode.json", effect="deny"),
            dict(action="external_directory", resource="*", effect="deny"),
            dict(action="skill", resource="*", effect="deny"),
            dict(action="skill", resource=NAME, effect="allow"),
        ],
        "providers": {
            "deepseek": {
                "settings": {"baseURL": "http://127.0.0.1:4097/v1"},
                "models": {model: {"name": MODELS[model]}},
            }
        },
    }


def job_tree(files, source, model=MODEL):
    mapping = {
        ".agents/skills/" + NAME + "/" + name: data
        for name, data in skill_files().items()
    }
    mapping["opencode.json"] = json.dumps(policy(model)).encode()
    mapping["source.json"] = json.dumps(source, ensure_ascii=False).encode()
    if (
        not files
        or len(files) > 200
        or sum(len(data) for data in files.values()) > 8 * 1024**2
    ):
        raise RunError("SOURCE_SIZE")
    if source.get("files") != {
        p: hashlib.sha256(data).hexdigest() for p, data in files.items()
    }:
        raise RunError("SOURCE_DIGEST")
    for path, data in files.items():
        if (
            not re.fullmatch(r"[\w./ +@-]{1,240}", path)
            or len(data) > 1048576
            or any(
                not part
                or part.startswith(".")
                or part.lower()
                in (
                    "agents.md",
                    "claude.md",
                    "opencode.json",
                    "opencode.jsonc",
                    "node_modules",
                    "mcp.json",
                    "skills",
                    "plugins",
                )
                for part in path.split("/")
            )
        ):
            raise RunError("SOURCE_PATH")
        mapping["repository/" + path] = data
    return mapping


def archive(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        if files is None:
            home = tarfile.TarInfo("home")
            home.type = tarfile.DIRTYPE
            home.mode = 0o700
            home.uid = home.gid = 1000
            tar.addfile(home)
        else:
            for name, data in sorted(files.items()):
                info = tarfile.TarInfo(name)
                info.mode = 0o444
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def seed(engine, image, volume, data):
    # Never start the seed container. Docker's archive API fills the named volume.
    c = engine.containers.create(
        image,
        ["python", "-I", "-c", "pass"],
        network_mode="none",
        runtime="runsc",
        labels=volume.attrs["Labels"],
        volumes={volume.name: {"bind": "/seed", "mode": "rw"}},
    )
    try:
        if not c.put_archive("/seed", archive(data)):
            raise RunError("VOLUME_INIT")
    finally:
        c.remove()


def reap(engine, image, scope, source):
    """Recover only a proven orphan after reacquiring this task's lease."""
    key = digest([scope, image, skill_digest(), source])
    name = "vbe-oc-" + key
    labels = {"vibeeval.authoring": key}
    try:
        old = engine.containers.get(name)
    except docker.errors.NotFound:
        return
    if old.name != name or old.labels != labels or old.attrs["Image"] != image:
        raise RunError("VOLUME_CONFLICT")
    pending = [
        m.get("Name", "")
        for m in old.attrs["Mounts"]
        if m.get("Type") == "volume" and m.get("Destination") == "/job"
    ]
    old.remove(force=True, v=False)
    for vol in pending:
        if re.fullmatch("vbe-input-[a-f0-9]{32}", vol):
            try:
                tmp = engine.volumes.get(vol)
                if tmp.attrs.get("Labels") == labels:
                    tmp.remove()
            except docker.errors.NotFound:
                pass


@contextmanager
def isolated(engine, image, scope, files, source, model=MODEL):
    if (
        not re.fullmatch("sha256:[0-9a-f]{64}", image)
        or engine.images.get(image).id != image
    ):
        raise RunError("IMAGE_MISMATCH")
    tree = job_tree(files, source, model)
    key = digest([scope, image, skill_digest(), source])
    labels = {"vibeeval.authoring": key}
    state_name = "vbe-oc-" + key
    try:
        state = engine.volumes.get(state_name)
    except docker.errors.NotFound:
        state = engine.volumes.create(name=state_name, labels=labels)
        if state.attrs.get("Labels") != labels:
            raise RunError("VOLUME_CONFLICT")
        try:
            seed(engine, image, state, None)
        except Exception:
            state.remove()
            raise
    if state.attrs.get("Labels") != labels:
        raise RunError("VOLUME_CONFLICT")
    inputs = engine.volumes.create(name="vbe-input-" + uuid4().hex, labels=labels)
    if inputs.attrs.get("Labels") != labels:
        raise RunError("VOLUME_CONFLICT")
    try:
        seed(engine, image, inputs, tree)
        proc = engine.containers.create(
            image,
            [
                "/usr/bin/python3.12",
                "-I",
                "-B",
                "-u",
                "-c",
                GUEST.read_text(encoding="utf-8"),
            ],
            entrypoint=[],
            working_dir="/job",
            stdin_open=True,
            labels=labels,
            name=state_name,
            runtime="runsc",
            network_mode="none",
            read_only=True,
            user="1000:1000",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            mem_limit="1g",
            memswap_limit="1g",
            nano_cpus=2000000000,
            pids_limit=256,
            tmpfs={"/tmp": "rw,nosuid,size=128m,mode=1777"},
            log_config={"Type": "none"},
            volumes={
                inputs.name: {"bind": "/job", "mode": "ro"},
                state.name: {"bind": "/state", "mode": "rw"},
            },
        )
        try:
            with proc.attach_socket(
                params={"stream": 1, "stdin": 1, "stdout": 1, "stderr": 1}
            ) as transport:
                proc.start()
                yield getattr(transport, "_sock", transport)
        finally:
            proc.remove(force=True, v=False)
    finally:
        inputs.remove()


class Channel:
    """Docker multiplex frames can split any JSON line, including a UTF-8 codepoint."""

    def __init__(self, connection, check):
        self.connection = connection
        self.check = check
        self.buffer = bytearray()

    def take(self, size):
        data = bytearray()
        while len(data) < size:
            self.check()
            self.connection.settimeout(1)
            try:
                chunk = self.connection.recv(size - len(data))
            except socket.timeout:
                continue
            if not chunk:
                raise RunError("DISCONNECTED")
            data.extend(chunk)
        return data

    def next(self):
        while b"\n" not in self.buffer:
            stream, length = struct.unpack(">BxxxI", self.take(8))
            if stream != 1 or length + len(self.buffer) > LIMIT + 65536:
                raise RunError("INVALID_FRAME")
            self.buffer.extend(self.take(length))
        line, _, self.buffer = self.buffer.partition(b"\n")
        return json.loads(line)

    def send(self, **obj):
        self.connection.settimeout(15)
        self.connection.sendall(json.dumps(obj, ensure_ascii=False).encode() + b"\n")


@dataclass(frozen=True)
class Answer:
    session: str
    text: str
    tools: tuple[tuple[str, str], ...]


class TurnProgress:
    """Stop repeated continuation or tool loops *before* the next reservation.

    The first request can include an entire older conversation. Ignore those
    calls. Re-reading a file at a different offset or with a new search is
    useful. Tool IDs, JSON whitespace and key order are not progress.
    """

    def __init__(self, files):
        self.remaining = 12 + min(20, len(files))
        self.seen = set()
        self.previous = None
        self.stalls = 0
        self.truncated = 0

    def before(self, payload):
        messages = payload.get("messages")
        if not isinstance(messages, list):
            raise RunError("MODEL_PROTOCOL")
        if self.truncated >= 2:
            raise RunError("MODEL_LENGTH")
        history = []
        for message in messages:
            if not isinstance(message, dict):
                raise RunError("MODEL_PROTOCOL")
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    raise RunError("MODEL_PROTOCOL")
                function = call.get("function") or {}
                if not isinstance(function, dict):
                    raise RunError("MODEL_PROTOCOL")
                args = function.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        pass
                try:
                    history.append(digest([function.get("name"), args]))
                except ValueError:
                    raise RunError("MODEL_PROTOCOL") from None
        count = len(history)
        if self.previous is not None:
            if count < self.previous:
                # Context compaction can change the visible tool history.
                self.stalls = 0
                self.seen.clear()
            else:
                additions = history[self.previous :]
                if additions and self.seen.issuperset(additions):
                    self.stalls += 1
                else:
                    self.stalls = 0
                self.seen.update(additions)
        self.previous = count
        if self.stalls >= 3 or not self.remaining:
            raise RunError("MODEL_STALLED")
        self.remaining -= 1


def relay(settings, channel, payload, usage, reserve, *, retry=True):
    if (
        settings.model not in MODELS
        or payload.get("model") != settings.model
        or not settings.api_key
    ):
        raise RunError("MODEL_CONFIGURATION")
    if not payload.get("stream") or not isinstance(payload.get("messages"), list):
        raise RunError("MODEL_PROTOCOL")
    # Reasoning tokens share the output window with the final JSON. Charge
    # the entire window before transmission, including any tool follow-ups.
    limit = 12288 if payload.get("thinking") == {"type": "enabled"} else 8192
    payload["max_tokens"] = min(int(payload.get("max_tokens", limit)), limit)
    if payload["max_tokens"] < 1:
        raise RunError("MODEL_PROTOCOL")
    payload["stream_options"] = {"include_usage": True}
    raw = json.dumps(payload, ensure_ascii=False).encode()
    reserve(len(raw), payload["max_tokens"])
    headers = {
        "Authorization": "Bearer " + settings.api_key,
        "Content-Type": "application/json",
    }
    # Retry connection setup or an explicit temporary refusal only. Never
    # replay an interrupted stream or a request with an unknown outcome.
    with httpx.Client(
        trust_env=False,
        timeout=120,
        transport=httpx.HTTPTransport(retries=1, trust_env=False),
    ) as client:
        with client.stream(
            "POST",
            settings.base_url + "/chat/completions",
            headers=headers,
            content=raw,
        ) as response:
            if retry and response.status_code == 503:
                response.close()
                time.sleep(1)
                channel.check()
                return relay(settings, channel, payload, usage, reserve, retry=False)
            if response.status_code != 200:
                codes = {
                    401: "MODEL_CONFIGURATION",
                    402: "MODEL_QUOTA",
                    403: "MODEL_FORBIDDEN",
                    429: "MODEL_LIMIT",
                }
                raise RunError(codes.get(response.status_code, "MODEL_UNAVAILABLE"))
            channel.send(status=200, mime="text/event-stream")
            total = 0
            meter = None
            truncated = False
            for line in response.iter_lines():
                channel.check()
                total += len(line)
                if total > 4 * LIMIT:
                    raise RunError("MODEL_SIZE")
                if line.startswith("data:") and line[5:].strip() != "[DONE]":
                    part = json.loads(line[5:])
                    if part.get("model") and part["model"] != settings.model:
                        raise RunError("MODEL_MISMATCH")
                    if any(
                        c.get("finish_reason") == "length"
                        for c in part.get("choices") or []
                    ):
                        truncated = True
                    if part.get("usage"):
                        meter = part["usage"]
                channel.send(chunk=base64.b64encode((line + "\n").encode()).decode())
            if not meter:
                raise RunError("MODEL_USAGE")
            usage(
                {
                    field: int(meter.get(field, 0))
                    for field in (
                        "prompt_tokens",
                        "completion_tokens",
                        "prompt_cache_hit_tokens",
                        "prompt_cache_miss_tokens",
                    )
                }
            )
            channel.send(done=True)
            return truncated


def completed_tools(messages):
    """Pair calls with tool responses only to decide whether to request JSON.

    This is not a receipt. Evidence still requires the completed read events
    from the isolated agent including every file cited in its answer.
    """
    pending = {}
    for message in messages:
        if message.get("role") == "assistant":
            for call in message.get("tool_calls") or []:
                fn = call.get("function") or {}
                name = fn.get("name")
                if name not in ("skill", "read") or not isinstance(call.get("id"), str):
                    continue
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        continue
                if not isinstance(args, dict) or "offset" in args or "limit" in args:
                    continue
                target = args.get("path" if name == "read" else "id")
                if isinstance(target, str):
                    pending[call["id"]] = name, target
        if message.get("role") == "tool" and isinstance(
            message.get("tool_call_id"), str
        ):
            pair = pending.pop(message.get("tool_call_id"), None)
            if pair and message.get("content"):
                yield pair


def structured_delivery(payload, complete):
    if not complete or not complete(completed_tools(payload["messages"])):
        return payload
    # End the tool phase after all selected files have been read. Never
    # substitute this request for the independent read-receipt check.
    return {
        **{
            k: v
            for k, v in payload.items()
            if k not in ("tools", "tool_choice", "parallel_tool_calls")
        },
        "response_format": {"type": "json_object"},
    }


def run_turn(
    engine,
    image,
    settings,
    *,
    scope,
    files,
    source,
    prompt,
    key,
    session=None,
    recover=False,
    notify,
    check,
    reserve,
    usage,
    timeout=600,
    complete=None,
    effort="none",
):
    if effort not in EFFORTS:
        raise RunError("MODEL_CONFIGURATION")
    if not re.fullmatch("[A-Za-z0-9_-]{1,128}", key) or (recover and not session):
        raise RunError("TURN_ID")
    end = time.monotonic() + timeout

    def guard():
        if time.monotonic() > end:
            raise RunError("TIMEOUT")
        check()

    guard()
    model = settings.model if settings is not None else MODEL
    with isolated(engine, image, scope, files, source, model) as connection:
        channel = Channel(connection, guard)
        channel.send(
            prompt=prompt,
            key=key,
            session=session,
            recover=recover,
            model=model,
            variant=EFFORTS[effort],
        )
        ready = False
        current = None
        progress = TurnProgress(files)
        truncated = False
        while True:
            guard()
            event = channel.next()
            kind = event["event"]
            if kind == "ready":
                if (
                    ready
                    or event["version"] != "2.5.1"
                    or event["skill"]
                    != hashlib.sha256(skill_files()["SKILL.md"]).hexdigest()
                ):
                    raise RunError("SKILL_MISMATCH")
                ready = True
            elif kind == "session" and ready:
                current = event["session"]
                if session and current != session:
                    raise RunError("SESSION_MISMATCH")
                notify(event)
            elif kind == "model" and current:
                if recover:
                    raise RunError("INTERRUPTED")
                progress.before(event["payload"])
                payload = effort_options(
                    structured_delivery(event["payload"], complete), effort
                )
                truncated = relay(settings, channel, payload, usage, reserve)
                if truncated:
                    progress.truncated += 1
            elif kind == "tool" and current:
                notify(event)
            elif kind == "result" and current:
                if truncated:
                    raise RunError("MODEL_LENGTH")
                return Answer(
                    current, event["text"], tuple(tuple(r) for r in event["tools"])
                )
            elif kind == "error":
                raise RunError(event["code"])
            else:
                raise RunError("RELAY_PROTOCOL")
