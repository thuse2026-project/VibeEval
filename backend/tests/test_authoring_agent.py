"""Protocol regressions for the isolated worker, using no model credentials."""

import hashlib
import io
import json
import socket
import struct
import tarfile
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.authoring import guest
from app.authoring import opencode as oc
from app.authoring.skill import KIT_FILES, skill_files


class RelayTests(unittest.TestCase):
    def test_immutable_input_archive_and_path_rules(self):
        paths = skill_files()
        self.assertEqual(len(paths), 5)
        self.assertEqual(set(paths), set(KIT_FILES))

        def install(path):
            return oc.job_tree(
                {path: b"x"}, {"files": {path: hashlib.sha256(b"x").hexdigest()}}
            )

        tree = install("project/main.py")
        with tarfile.open(fileobj=io.BytesIO(oc.archive(tree))) as archive:
            self.assertTrue(
                all(item.isfile() and item.mode == 0o444 for item in archive)
            )
            self.assertEqual(
                archive.extractfile("repository/project/main.py").read(), b"x"
            )
            self.assertEqual(
                archive.extractfile(".agents/skills/" + oc.NAME + "/SKILL.md").read(),
                paths["SKILL.md"],
            )
        cfg = json.loads(tree["opencode.json"])
        allow = {r["action"] for r in cfg["permissions"] if r["effect"] == "allow"}
        self.assertEqual(allow, {"read", "grep", "glob", "skill"})
        self.assertNotIn("apiKey", str(cfg))
        for path in (
            "/main",
            "../x",
            "main/.git/HEAD",
            "foo/.env",
            "mcp.json",
            "AGENTS.md",
            "a/OPENCODE.JSON",
            "a\\b",
            "plugins/run.ts",
        ):
            with self.assertRaisesRegex(oc.RunError, "SOURCE_PATH"):
                install(path)
        with self.assertRaisesRegex(oc.RunError, "SOURCE_DIGEST"):
            oc.job_tree({"app.py": b"y"}, {"files": {}})

    def test_multiplex_frames_disconnection_and_cancel(self):
        def frame(stream, payload):
            return struct.pack(">BxxxI", stream, len(payload)) + payload

        data = '{"text":"你好"}\n'.encode()
        left, right = socket.socketpair()
        with left, right:
            channel = oc.Channel(left, lambda: None)
            right.sendall(frame(1, data[:10]) + frame(1, data[10:] + data))
            self.assertEqual(channel.next(), {"text": "你好"})
            self.assertEqual(channel.next(), {"text": "你好"})
            right.sendall(frame(2, b"private"))
            with self.assertRaisesRegex(oc.RunError, "INVALID_FRAME"):
                channel.next()
            right.shutdown(socket.SHUT_WR)
            with self.assertRaisesRegex(oc.RunError, "DISCONNECTED"):
                channel.next()
        with self.assertRaisesRegex(oc.RunError, "CANCELLED"):
            oc.Channel(Mock(), Mock(side_effect=oc.RunError("CANCELLED"))).take(3)

    def test_model_gateway_reserves_before_request_counts_exact_usage(self):
        llm = SimpleNamespace(
            base_url="http://127.0.0.1:1/v1", api_key="test-only", model=oc.MODEL
        )
        channel = Mock()
        reserve = Mock(side_effect=oc.RunError("BUDGET"))
        usage = Mock()
        payload = {
            "model": oc.MODEL,
            "stream": True,
            "messages": [],
            "max_tokens": 30000,
        }
        with patch.object(oc.httpx, "Client") as client:
            with self.assertRaisesRegex(oc.RunError, "BUDGET"):
                oc.relay(llm, channel, payload, usage, reserve)
            client.assert_not_called()
            reserve.side_effect = None
            response = Mock(status_code=200)
            http = client.return_value.__enter__.return_value
            http.stream.return_value.__enter__.return_value = response
            response.iter_lines.return_value = [
                'data: {"usage":{"prompt_tokens":30,"completion_tokens":12}}',
                "data: [DONE]",
            ]
            oc.relay(llm, channel, payload, usage, reserve)
            self.assertEqual(reserve.call_args.args[1], 8192)
            self.assertEqual(
                http.stream.call_args.args[1], llm.base_url + "/chat/completions"
            )
            self.assertEqual(usage.call_args.args[0]["completion_tokens"], 12)
            self.assertNotIn("test-only", str(channel.send.call_args_list))
            response.iter_lines.return_value = ["data: [DONE]"]
            with self.assertRaisesRegex(oc.RunError, "MODEL_USAGE"):
                oc.relay(llm, channel, payload, usage, reserve)
            response.status_code = 429
            with self.assertRaisesRegex(oc.RunError, "MODEL_LIMIT"):
                oc.relay(llm, channel, payload, usage, reserve)
            with self.assertRaisesRegex(oc.RunError, "MODEL_CONFIGURATION"):
                oc.relay(
                    llm, channel, {**payload, "model": "elsewhere"}, usage, reserve
                )

    def test_recover_never_calls_paid_model_or_crosses_sessions(self):
        ready = {
            "event": "ready",
            "version": "2.5.1",
            "skill": hashlib.sha256(skill_files()["SKILL.md"]).hexdigest(),
        }
        session = {"event": "session", "session": "s1"}
        for events, failure in [
            ([{**ready, "version": "next"}], "SKILL_MISMATCH"),
            ([ready, {**session, "session": "s2"}], "SESSION_MISMATCH"),
            ([ready, session, {"event": "model"}], "INTERRUPTED"),
            ([ready, {"event": "result"}], "RELAY_PROTOCOL"),
            (
                [ready, session, {"event": "error", "code": "INTERRUPTED"}],
                "INTERRUPTED",
            ),
        ]:
            with (
                patch.object(oc, "isolated", return_value=nullcontext()),
                patch.object(oc, "Channel") as channel,
                patch.object(oc, "relay") as proxy,
            ):
                channel.return_value.next.side_effect = events
                with self.assertRaisesRegex(oc.RunError, failure):
                    oc.run_turn(
                        None,
                        None,
                        None,
                        scope="task",
                        files={},
                        source={},
                        prompt="x",
                        key="k",
                        session="s1",
                        recover=True,
                        check=Mock(),
                        usage=Mock(),
                        reserve=Mock(),
                        notify=Mock(),
                    )
                proxy.assert_not_called()

    def test_guest_recovery_rejects_missing_or_quoted_turn(self):
        job = {"session": "s", "key": "first", "recover": True}
        api = Mock(return_value={"data": {"id": "s"}})
        user = {"type": "user", "text": "[vibe-turn:first]\nhello"}
        ready = {"type": "idle", "outcome": "succeeded"}
        assistant = {
            "type": "assistant",
            "model": {"id": oc.MODEL},
            "content": [
                {
                    "type": "tool",
                    "name": "read",
                    "state": {
                        "status": "completed",
                        "input": {"path": "/job/repository/main.py"},
                    },
                },
                {"type": "text", "text": "answer"},
            ],
        }
        for rows, expected in [
            ([user], "error"),
            ([ready, assistant, {**user, "text": "quoted " + user["text"]}], "error"),
            ([ready, assistant, user], "result"),
        ]:
            with (
                patch.object(guest, "messages", return_value=rows),
                patch.object(guest, "emit") as emit,
                patch.object(guest.time, "sleep"),
            ):
                guest.turn(api, job)
                self.assertEqual(emit.call_args.kwargs["event"], expected)
                if expected == "result":
                    self.assertEqual(emit.call_args.kwargs["text"], "answer")
        self.assertTrue(all(len(call.args) == 1 for call in api.call_args_list))
