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

from app.authoring import catalog, metering
from app.authoring.skill import skill_digest, skill_files
from app.exam_flow.types import digest

NAME = "vibeeval-question-authoring"
MODEL = catalog.FLASH
MODELS = catalog.NAMES
EFFORTS = {k: ("high" if k == "medium" else k) for k in catalog.EFFORT_NAMES}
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
    if effort == "medium" and record.get("model") != catalog.HELIUM:
        return " · 思考 medium（按 high 执行）"
    return " · 思考 " + effort


def effort_options(payload, effort, *, model=MODEL, signatures=None):
    """Only the worker can select the upstream thinking mode.

    The native OpenCode variant governs tool-history serialization. At the
    DeepSeek boundary preserve the requested alias (medium maps to high).
    Never log, extract or persist reasoning text in a job or its receipts.
    """
    if not catalog.supported(model, effort, legacy=True):
        raise RunError("MODEL_CONFIGURATION")
    if model == catalog.HELIUM:
        # Only a host-controlled reasoning_effort crosses this adapter.
        request = {
            key: payload[key]
            for key in (
                "model",
                "stream",
                "tools",
                "tool_choice",
                "response_format",
                "max_tokens",
            )
            if key in payload
        }
        messages = []
        for message in payload["messages"]:
            row = {
                k: v
                for k, v in message.items()
                if k in ("role", "name", "content", "tool_calls", "tool_call_id")
            }
            if row.get("tool_calls"):
                row["tool_calls"] = [
                    {
                        **{
                            k: v
                            for k, v in call.items()
                            if k in ("id", "function", "type")
                        },
                        **(signatures or {}).get(call.get("id"), {}),
                    }
                    for call in row["tool_calls"]
                ]
            messages.append(row)
        return dict(**request, messages=messages, reasoning_effort=effort)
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
    local = "http://127.0.0.1:4097/v1"
    spec = catalog.CAPABILITIES[model]
    if model == catalog.HELIUM:
        provider = {
            "name": "AIHubMix",
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": local, "apiKey": "{env:VIBE_LOCAL_TOKEN}"},
            "models": {
                model: {
                    "name": spec.name,
                    "modelID": model,
                    "capabilities": {
                        "tools": True,
                        "input": ["text"],
                        "output": ["text"],
                    },
                    "limit": {"context": spec.context, "output": 8192},
                }
            },
        }
    else:
        provider = {
            "settings": {"baseURL": local},
            "models": {model: {"name": spec.name}},
        }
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
        "providers": {spec.provider: provider},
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


def helium_delta(part, ids, signatures):
    """Keep opaque function signatures only in the worker's session memory."""
    for choice in part.get("choices") or []:
        delta = choice.get("delta") or {}
        for field in (
            "reasoning",
            "reasoning_content",
            "reasoning_details",
            "thoughts",
        ):
            delta.pop(field, None)
        for tool in delta.get("tool_calls") or []:
            index = tool.get("index", 0)
            if tool.get("id"):
                ids[index] = tool["id"]
            extra = {
                k: tool.pop(k)
                for k in ("extra_content", "thought_signature", "thoughtSignature")
                if k in tool
            }
            if extra and index in ids:
                signatures.setdefault(ids[index], {}).update(extra)


def _forward(response, channel, model, receipt, signatures):
    # A cancelled lease must not write a result. Drain only this response so
    # even the last usage frame can settle its already-existing reservation.
    total, ids = 0, {}
    truncated = False
    disconnected = None
    interim = None
    try:
        channel.send(status=200, mime="text/event-stream")
    except OSError as error:
        disconnected = error
    for line in response.iter_lines():
        total += len(line)
        if total > 4 * LIMIT:
            raise RunError("MODEL_SIZE")
        if line.startswith("data:") and line[5:].strip() == "[DONE]" and interim:
            receipt["actual"] = interim
            interim = None
        if line.startswith("data:") and line[5:].strip() != "[DONE]":
            part = json.loads(line[5:])
            if part.get("model"):
                if part["model"] != model:
                    receipt["mismatch"] = True
                receipt["identified"] = True
            if any(
                c.get("finish_reason") == "length" for c in part.get("choices") or []
            ):
                truncated = True
            if part.get("usage"):
                counters = metering.normalize(part["usage"])
                # Helium can include cumulative counters on every SSE frame.
                # A dropped stream without an end marker or final usage frame
                # cannot establish the final completion charge.
                choices = part.get("choices")
                if choices and not any(c.get("finish_reason") for c in choices):
                    interim = counters
                    receipt["actual"] = {
                        k: v for k, v in counters.items() if k.startswith("prompt_")
                    }
                else:
                    interim = None
                    receipt["actual"] = counters
            if model == catalog.HELIUM:
                helium_delta(part, ids, signatures)
                line = "data: " + json.dumps(part, ensure_ascii=False)
        if not disconnected and not receipt["mismatch"]:
            try:
                channel.check()
                channel.send(chunk=base64.b64encode((line + "\n").encode()).decode())
            except Exception as error:
                disconnected = error
    return truncated, disconnected


def _receive(response, channel, model, receipt, signatures):
    try:
        truncated, disconnected = _forward(
            response, channel, model, receipt, signatures
        )
    finally:
        # A transport/parser failure after the usage frame must not bypass
        # model verification when the outer relay settles the receipt.
        if (
            (model == catalog.HELIUM or receipt.get("require_model"))
            and not receipt.get("identified")
            and receipt["actual"]
        ):
            receipt["mismatch"] = True
    if disconnected:
        raise disconnected
    if receipt["mismatch"]:
        raise RunError("MODEL_MISMATCH")
    if (
        not receipt["actual"].get("prompt_tokens")
        or "completion_tokens" not in receipt["actual"]
    ):
        raise RunError("MODEL_USAGE")
    channel.send(done=True)
    return truncated


def relay(settings, channel, payload, usage, reserve, *, retry=True, signatures=None):
    if (
        settings.model not in MODELS
        or payload.get("model") != settings.model
        or not settings.api_key
    ):
        raise RunError("MODEL_CONFIGURATION")
    if not payload.get("stream") or not isinstance(payload.get("messages"), list):
        raise RunError("MODEL_PROTOCOL")
    limit = 12288 if payload.get("thinking") == {"type": "enabled"} else 8192
    payload["max_tokens"] = min(int(payload.get("max_tokens", limit)), limit)
    if payload["max_tokens"] < 1:
        raise RunError("MODEL_PROTOCOL")
    payload["stream_options"] = {"include_usage": True}
    raw = json.dumps(payload, ensure_ascii=False).encode()
    headers = {
        "Authorization": "Bearer " + settings.api_key,
        "Content-Type": "application/json",
    }
    if signatures is None:
        signatures = {}
    # Every transmitted request, including an explicit 503 retry, gets its own
    # immutable rate and receipt. Never replay a stream of uncertain outcome.
    call_id = reserve(len(raw), payload["max_tokens"])
    receipt = dict(actual={}, mismatch=False, require_model=isinstance(call_id, str))
    try:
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
                if response.status_code == 200:
                    return _receive(
                        response, channel, settings.model, receipt, signatures
                    )
                try:
                    body = json.loads(response.read())
                    if isinstance(body, dict):
                        receipt["actual"] = metering.normalize(body.get("usage"))
                        if receipt["actual"] or "model" in body:
                            receipt["mismatch"] = body.get("model") != settings.model
                except (ValueError, TypeError):
                    pass
                if not (
                    retry and response.status_code == 503 and not receipt["actual"]
                ):
                    codes = {
                        401: "MODEL_CONFIGURATION",
                        402: "MODEL_QUOTA",
                        403: "MODEL_FORBIDDEN",
                        429: "MODEL_LIMIT",
                    }
                    raise RunError(codes.get(response.status_code, "MODEL_UNAVAILABLE"))
    finally:
        if isinstance(call_id, str):
            usage(receipt["actual"], call_id=call_id, mismatch=receipt["mismatch"])
        elif receipt["actual"]:
            usage(receipt["actual"])
    time.sleep(1)
    channel.check()
    return relay(
        settings, channel, payload, usage, reserve, retry=False, signatures=signatures
    )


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
    signatures=None,
):
    model = settings.model if settings is not None else MODEL
    if not catalog.supported(model, effort, legacy=True):
        raise RunError("MODEL_CONFIGURATION")
    if signatures is None:
        signatures = {}
    if not re.fullmatch("[A-Za-z0-9_-]{1,128}", key) or (recover and not session):
        raise RunError("TURN_ID")
    end = time.monotonic() + timeout

    def guard():
        if time.monotonic() > end:
            raise RunError("TIMEOUT")
        check()

    guard()
    with isolated(engine, image, scope, files, source, model) as connection:
        channel = Channel(connection, guard)
        channel.send(
            prompt=prompt,
            key=key,
            session=session,
            recover=recover,
            model=model,
            variant=effort if model == catalog.HELIUM else EFFORTS[effort],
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
                    structured_delivery(event["payload"], complete),
                    effort,
                    model=model,
                    signatures=signatures,
                )
                truncated = relay(
                    settings, channel, payload, usage, reserve, signatures=signatures
                )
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
