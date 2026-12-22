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

from app.authoring import agent, call_notation, guest, prompts
from app.authoring import opencode as oc
from app.authoring.skill import KIT_FILES, skill_files
from app.llm.config import LLMSettings


class RelayTests(unittest.TestCase):
    def test_thinking_is_worker_owned_and_preserves_tool_context(self):
        initial = dict(
            messages=[dict(role="user", content="read")],
            tools=[{"name": "read"}],
            thinking={"type": "disabled"},
            reasoning_effort="max",
            model=oc.MODEL,
            stream=True,
        )
        configured = oc.effort_options(initial, "medium")
        self.assertEqual(oc.EFFORTS["medium"], "high")
        self.assertEqual(configured["reasoning_effort"], "medium")
        self.assertEqual(configured["thinking"], {"type": "enabled"})
        self.assertEqual(initial["reasoning_effort"], "max")
        self.assertEqual(initial["thinking"], {"type": "disabled"})
        disabled = oc.effort_options(configured, "none")
        self.assertNotIn("reasoning_effort", disabled)
        self.assertEqual(disabled["thinking"], {"type": "disabled"})
        with self.assertRaisesRegex(oc.RunError, "MODEL_CONFIGURATION"):
            oc.effort_options(initial, "from_repository")
        initial["messages"].append({"role": "assistant", "tool_calls": []})
        with self.assertRaisesRegex(oc.RunError, "MODEL_PROTOCOL"):
            oc.effort_options(initial, "medium")
        initial["messages"][-1]["reasoning_content"] = "opaque-test-field"
        configured = oc.effort_options(initial, "medium")
        self.assertEqual(configured["messages"], initial["messages"])
        reserve = Mock(side_effect=oc.RunError("BUDGET"))
        with patch.object(oc.httpx, "Client") as client:
            with self.assertRaisesRegex(oc.RunError, "BUDGET"):
                oc.relay(
                    LLMSettings("http://localhost", "test", oc.MODEL),
                    Mock(),
                    configured,
                    Mock(),
                    reserve,
                )
            client.assert_not_called()
        self.assertEqual(reserve.call_args.args[1], 12288)
        self.assertNotIn("opaque-test-field", str(reserve.call_args))

    def test_effort_change_starts_fresh_and_does_not_reuse_completed_turn(self):
        cfg = SimpleNamespace(
            effort="medium",
            timeout=90,
            engine=Mock(),
            cli="test",
            audit_model=oc.MODEL,
            llm=LLMSettings("http://localhost", "x", oc.MODEL),
        )
        lease = Mock(owner="local", task="item", item="q1", id="lease", attempt=1)
        member = agent.Agent(
            lease,
            cfg,
            agent.Inputs(
                {"scope": {"repository": "example/demo", "version": "abc"}},
                {"main.py": "x"},
                {},
                {},
                {},
            ),
        )
        member.sessions["author"] = dict(scope="old", session="old-id", model=oc.MODEL)
        member.journal["draft"] = dict(
            model=oc.MODEL, role="author", request=agent.digest("row"), result="{}"
        )
        with self.assertRaisesRegex(oc.RunError, "CHECKPOINT_MISMATCH"):
            member.turn("draft", "author", "row")

        def answer(*args, **kwargs):
            self.assertEqual(kwargs["effort"], "medium")
            self.assertIsNone(kwargs["session"])
            self.assertNotEqual(kwargs["scope"], "old")
            kwargs["notify"]({"event": "session", "session": "fresh"})
            kwargs["reserve"](50, 200)
            return oc.Answer("fresh", "{}", ())

        with patch.object(oc, "run_turn", side_effect=answer):
            trace = member.turn("plan", "author", "plan")
        self.assertEqual(trace["effort"], "medium")
        self.assertEqual(member.sessions["author"]["effort"], "medium")
        lease.reserve.assert_called_once_with(50, 200, model=oc.MODEL, effort="medium")

    def test_finish_in_json_only_after_the_small_repository_and_skill_reads(self):
        files = {"stock.py": b"x=0"}
        messages = []
        payload = {
            "messages": messages,
            "tools": ["read"],
            "tool_choice": "auto",
            "parallel_tool_calls": True,
        }
        paths = [
            "source.json",
            *(".agents/skills/" + oc.NAME + "/" + p for p in KIT_FILES[1:4]),
            "repository/stock.py",
        ]
        plan = [("skill", {"id": oc.NAME})] + [
            ("read", {"path": "/job/" + p}) for p in paths
        ]
        for i, (name, args) in enumerate(plan):
            fn = {"name": name, "arguments": json.dumps(args)}
            messages.append(
                {"role": "assistant", "tool_calls": [{"id": str(i), "function": fn}]}
            )
            self.assertIs(
                oc.structured_delivery(
                    payload, lambda events: agent.all_inputs_read(events, files)
                ),
                payload,
            )
            messages.append({"role": "tool", "tool_call_id": str(i), "content": "read"})
        for other in ({**files, "more.py": b"y=2"}, {"stock.py": b"x" * 16001}):
            self.assertIs(
                oc.structured_delivery(
                    payload, lambda events: agent.all_inputs_read(events, other)
                ),
                payload,
            )
        result = oc.structured_delivery(
            payload, lambda events: agent.all_inputs_read(events, files)
        )
        self.assertEqual(
            result, {"messages": messages, "response_format": {"type": "json_object"}}
        )
        self.assertIn("tools", payload)
        messages[-2]["tool_calls"][0]["function"]["arguments"] = json.dumps(
            {"path": "repository/stock.py", "limit": 1}
        )
        self.assertFalse(agent.all_inputs_read(oc.completed_tools(messages), files))
        self.assertIs(oc.structured_delivery(payload, None), payload)

    def test_role_selection_is_worker_owned_and_rejects_stale_or_wrong_models(self):
        pro = "deepseek-v4-pro"
        self.assertEqual(list(oc.policy(pro)["providers"]["deepseek"]["models"]), [pro])
        with self.assertRaisesRegex(oc.RunError, "MODEL_CONFIGURATION"):
            oc.policy("other")
        cfg = SimpleNamespace(
            audit_model=pro, llm=LLMSettings("http://localhost", "x", oc.MODEL)
        )
        member = agent.Agent(
            Mock(),
            cfg,
            agent.Inputs(
                {
                    "scope": {"repository": "example/demo", "version": "abc"},
                    "model": "other",
                },
                {"main.py": "x"},
                {},
                {},
                {},
            ),
        )
        self.assertEqual(member.model_for("audit"), pro)
        self.assertEqual(member.model_for("reconcile"), pro)
        self.assertEqual(member.model_for("author"), oc.MODEL)
        member.journal["audit"] = {
            "model": oc.MODEL,
            "request": agent.digest("test"),
            "role": "audit",
        }
        with self.assertRaisesRegex(oc.RunError, "CHECKPOINT_MISMATCH"):
            member.turn("audit", "audit", "test")
        with patch.object(oc.httpx, "Client") as client:
            response = Mock(status_code=200)
            client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value = (
                response
            )
            response.iter_lines.return_value = ['data: {"model":"deepseek-v4-pro"}']
            with self.assertRaisesRegex(oc.RunError, "MODEL_MISMATCH"):
                oc.relay(
                    cfg.llm,
                    Mock(),
                    dict(model=oc.MODEL, stream=True, messages=[]),
                    Mock(),
                    Mock(),
                )

    def test_explicit_operations_and_single_line_citations_preserve_limits(self):
        self.assertEqual(
            call_notation.lower(
                [
                    {"let": "x", "call": "shop.new()"},
                    {"expect": False, "call": "x.available()"},
                    {"raises": "ValueError", "call": "x.get(0)"},
                ]
            ),
            call_notation.lower(
                [
                    "x = shop.new()",
                    ["x.available()", False],
                    "raises(ValueError, x.get(0))",
                ]
            ),
        )
        for item in [
            {"let": "x", "call": "shop.new()", "expect": 0},
            {"let": "x; exit()", "call": "shop.new()"},
            {"call": "x = shop.new()", "expect": 0},
            {"call": "shop.new()"},
        ]:
            with self.assertRaisesRegex(ValueError, "第 1 条操作"):
                call_notation.lower([item])
        source = {"main.py": "line one\nline two"}
        ref = prompts.Quote.model_validate({"path": "main.py", "line": 2}).locate(
            source
        )
        self.assertEqual((ref.start, ref.end, ref.quote), (2, 2, "line two"))
        with self.assertRaises(ValueError):
            prompts.Quote.model_validate({"path": "main.py", "line": 2, "end": 3})
        with self.assertRaises(ValueError):
            prompts.Quote.model_validate({"path": "main.py", "line": 3}).locate(source)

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

    def test_limit_continuations_before_reservation_and_ignore_old_sessions(self):
        progress = oc.TurnProgress({})
        history = []

        def read(offset):
            args = dict(path="read.py", offset=offset)
            if len(history) % 2:
                args = dict(reversed(list(args.items())))
            history.append(
                {
                    "tool_calls": [
                        dict(
                            id=len(history),
                            function=dict(name="read", arguments=json.dumps(args)),
                        )
                    ]
                }
            )
            progress.before({"messages": history})

        read(1)  # old session
        read(1)
        self.assertEqual(progress.stalls, 0)
        read(1)
        read(1)
        read(2)  # a new offset counts
        self.assertEqual(progress.stalls, 0)
        read(2)
        read(1)
        with self.assertRaisesRegex(oc.RunError, "MODEL_STALLED"):
            read(2)
        progress = oc.TurnProgress({"a": "test"})
        for _ in range(progress.remaining):
            progress.before(dict(messages=[]))
        with self.assertRaisesRegex(oc.RunError, "MODEL_STALLED"):
            progress.before(dict(messages=[]))

    def test_length_limit_and_usage_of_last_incomplete_stream(self):
        ready = dict(
            event="ready",
            version="2.5.1",
            skill=hashlib.sha256(skill_files()["SKILL.md"]).hexdigest(),
        )
        model = dict(
            event="model", payload=dict(model=oc.MODEL, stream=True, messages=[])
        )
        llm = LLMSettings("http://localhost", "test", oc.MODEL)
        for endings, calls in [
            ([model, model, model], 2),
            ([model, dict(event="result", text="{}", tools=[])], 1),
        ]:
            with (
                patch.object(oc, "isolated", return_value=nullcontext()),
                patch.object(oc, "Channel") as channel,
                patch.object(oc.httpx, "Client") as client,
            ):
                response = Mock(status_code=200)
                client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value = (
                    response
                )
                response.iter_lines.return_value = [
                    'data: {"choices":[{"finish_reason":"length"}]}',
                    'data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":8192}}',
                ]
                channel.return_value.next.side_effect = [
                    ready,
                    dict(event="session", session="safe"),
                    *endings,
                ]
                reserve, usage = Mock(), Mock()
                with self.assertRaisesRegex(oc.RunError, "MODEL_LENGTH"):
                    oc.run_turn(
                        None,
                        None,
                        llm,
                        scope="turn",
                        files={},
                        source={},
                        prompt="x",
                        key="k",
                        check=Mock(),
                        notify=Mock(),
                        reserve=reserve,
                        usage=usage,
                    )
                self.assertEqual(reserve.call_count, calls)
                self.assertEqual(usage.call_count, calls)
                self.assertEqual(usage.call_args.args[0]["completion_tokens"], 8192)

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
