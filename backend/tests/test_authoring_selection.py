"""Model choice, lease-bound receipts, provider adapters and isolated grading."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import test_authoring_studio as studio

from app.authoring import (
    agent,
    catalog,
    jobs,
    metering,
    opencode,
    pricing,
    records,
    worker,
)
from app.grading import four_worker
from app.llm.client import LLMClient, error_receipt
from app.llm.config import LLMError, LLMSettings

FLASH, PRO, HELIUM = catalog.FLASH, catalog.PRO, catalog.HELIUM
COUNTERS = dict(prompt_tokens=100, completion_tokens=30, prompt_cache_hit_tokens=70)


class ModelAdapters(unittest.TestCase):
    def test_operator_can_only_narrow_efforts_and_cannot_rewrite_old_proofs(self):
        restrictions = {
            FLASH: ["none", "low", "minimal"],
            PRO: ["low"],
            HELIUM: ["high", "none"],
        }
        with patch.dict(
            os.environ,
            {
                "VIBEEVAL_AUTHORING_MODELS": ",".join((FLASH, PRO, HELIUM)),
                "VIBEEVAL_AUTHORING_EFFORTS": json.dumps(restrictions),
            },
        ):
            options = pricing.menu()["options"]
            self.assertEqual([o["model"] for o in options], [FLASH, PRO])
            self.assertEqual([e["id"] for e in options[0]["efforts"]], ["none", "low"])
            self.assertEqual(options[1]["default_effort"], "low")
            self.assertFalse(catalog.selectable(PRO, "medium", legacy=True))
            self.assertFalse(
                catalog.permitted(dict(model=PRO, audit_model=PRO, effort="high"))
            )
            self.assertTrue(catalog.supported(PRO, "high"))
            self.assertTrue(
                catalog.permitted(dict(model=PRO, audit_model=FLASH, effort="low"))
            )
            for invalid in ("broken", "[]", '{"typo":["low"]}'):
                os.environ["VIBEEVAL_AUTHORING_EFFORTS"] = invalid
                self.assertEqual(pricing.menu()["options"], [])

    def test_broken_provider_does_not_disable_a_healthy_one_or_borrow_its_key(self):
        with (
            patch.dict(
                os.environ,
                {
                    "VIBEEVAL_AUTHORING_MODELS": ",".join((FLASH, HELIUM)),
                    "VIBEEVAL_AUTHORING_LLM_API_KEY": "author",
                    "VIBEEVAL_AUTHORING_AIHUBMIX_API_KEY": "channel",
                },
                clear=True,
            ),
            self.assertLogs(level="WARNING") as log,
        ):
            for url in (
                "https://[bad",
                "https://base:bad",
                "https://base/v1/models",
                "https://base:0",
                "https://a b",
            ):
                os.environ["VIBEEVAL_AUTHORING_AIHUBMIX_BASE_URL"] = url
                normal, other = worker.provider_settings()
                self.assertEqual(normal.model, FLASH)
                self.assertIsNone(other)
            del os.environ["VIBEEVAL_AUTHORING_AIHUBMIX_BASE_URL"]
            del os.environ["VIBEEVAL_AUTHORING_LLM_API_KEY"]
            normal, other = worker.provider_settings()
            self.assertIsNone(normal)
            self.assertEqual(other.model, HELIUM)
            del os.environ["VIBEEVAL_AUTHORING_AIHUBMIX_API_KEY"]
            with self.assertRaisesRegex(opencode.RunError, "MODEL_CONFIGURATION"):
                worker.provider_settings()
            self.assertNotIn("channel", str(log.output))
            self.assertNotIn("https", str(log.output))

    def test_caps_and_upstream_parameter_matrix(self):
        for model, spec in catalog.CAPABILITIES.items():
            for effort in [
                "none",
                "minimal",
                "low",
                "medium",
                "high",
                "max",
                "invalid",
            ]:
                with self.subTest(model=model, effort=effort):
                    payload = dict(
                        stream=True,
                        messages=[],
                        model=model,
                        thinking={"type": "auto"},
                        reasoning_effort="untrusted",
                    )
                    if not catalog.supported(model, effort, legacy=True):
                        with self.assertRaisesRegex(
                            opencode.RunError, "MODEL_CONFIGURATION"
                        ):
                            opencode.effort_options(payload, effort, model=model)
                        continue
                    self.assertEqual(
                        list(opencode.policy(model)["providers"]), [spec.provider]
                    )
                    data = opencode.effort_options(payload, effort, model=model)
                    with patch.object(opencode.httpx, "Client") as client:
                        send = client.return_value.__enter__.return_value.stream
                        resp = send.return_value.__enter__.return_value
                        resp.status_code = 200
                        resp.iter_lines.return_value = [
                            "data: " + json.dumps(dict(model=model, usage=COUNTERS)),
                            "data: [DONE]",
                        ]
                        usage = Mock()
                        opencode.relay(
                            LLMSettings("http://localhost", "test", model),
                            Mock(),
                            data,
                            usage,
                            lambda *_: "id",
                        )
                        body = json.loads(send.call_args.kwargs["content"])
                        self.assertEqual(body["model"], model)
                        self.assertEqual(
                            body.get("reasoning_effort"),
                            None if effort == "none" else effort,
                        )
                        self.assertEqual(
                            body["stream_options"], dict(include_usage=True)
                        )
                        if model == HELIUM:
                            self.assertNotIn("thinking", body)
                        else:
                            self.assertEqual(
                                body["thinking"]["type"],
                                "disabled" if effort == "none" else "enabled",
                            )
                        usage.assert_called_once_with(
                            metering.normalize(COUNTERS), call_id="id", mismatch=False
                        )

    def test_helium_tool_signature_and_private_reasoning_are_not_guest_or_db_fields(
        self,
    ):
        cache = {}
        part = dict(
            choices=[
                dict(
                    delta=dict(
                        reasoning="private",
                        tool_calls=[
                            dict(
                                index=0,
                                id="tool",
                                extra_content=dict(
                                    google=dict(thought_signature="opaque")
                                ),
                            )
                        ],
                    )
                )
            ]
        )
        opencode.helium_delta(part, {}, cache)
        self.assertNotIn("opaque", str(part))
        self.assertNotIn("private", str(part))
        payload = dict(
            model=HELIUM,
            stream=True,
            messages=[
                dict(
                    role="assistant",
                    tool_calls=[
                        dict(id="tool", type="function", thought_signature="spoof")
                    ],
                    reasoning_content="private",
                )
            ],
            api_key="forbidden",
        )
        outbound = opencode.effort_options(
            payload, "low", model=HELIUM, signatures=cache
        )
        self.assertIn("opaque", str(outbound))
        for value in ("private", "spoof", "forbidden"):
            self.assertNotIn(value, str(outbound))
        with patch.dict(
            os.environ,
            {
                "VIBEEVAL_AUTHORING_LLM_API_KEY": "author",
                "VIBEEVAL_AUTHORING_AIHUBMIX_API_KEY": "router",
            },
        ):
            self.assertEqual(worker.model_settings(PRO).api_key, "author")
            self.assertEqual(worker.model_settings(HELIUM).api_key, "router")
            self.assertNotIn("router", repr(worker.model_settings(HELIUM)))
            os.environ["VIBEEVAL_AUTHORING_AIHUBMIX_BASE_URL"] = (
                "http://example.invalid"
            )
            with self.assertRaisesRegex(opencode.RunError, "MODEL_CONFIGURATION"):
                worker.model_settings(HELIUM)

    def test_cancel_retry_error_receipts_and_mismatch(self):
        settings = LLMSettings("http://localhost", "test", FLASH)
        channel, usage, reserve = (
            Mock(),
            Mock(),
            Mock(side_effect=["first", "retry", "third", "fourth"]),
        )
        channel.check.side_effect = [None, jobs.Stale()]
        payload = dict(model=FLASH, messages=[], stream=True)
        with (
            patch.object(opencode.httpx, "Client") as client,
            patch.object(opencode.time, "sleep"),
        ):
            stream = client.return_value.__enter__.return_value.stream
            r = stream.return_value.__enter__.return_value
            r.read.return_value = b"{}"
            first = Mock(status_code=503)
            first.read.return_value = b"{}"
            stream.return_value.__enter__.side_effect = [first, r, r, r]
            r.status_code = 200
            r.iter_lines.return_value = [
                "data: {}",
                "data: " + json.dumps(dict(model=FLASH, usage=COUNTERS)),
            ]
            with self.assertRaises(jobs.Stale):
                opencode.relay(settings, channel, payload, usage, reserve)
            self.assertEqual(usage.call_count, 2)
            self.assertEqual(usage.call_args_list[0].args[0], {})
            self.assertEqual(usage.call_args_list[1].kwargs["call_id"], "retry")
            self.assertEqual(usage.call_args.args[0], metering.normalize(COUNTERS))
            channel.check.side_effect = None
            r.status_code = 503
            r.read.return_value = json.dumps(
                {"model": FLASH, "usage": COUNTERS}
            ).encode()
            with self.assertRaisesRegex(opencode.RunError, "MODEL_UNAVAILABLE"):
                opencode.relay(settings, channel, payload, usage, reserve)
            usage.assert_called_with(
                metering.normalize(COUNTERS), call_id="third", mismatch=False
            )
            r.status_code = 200
            r.iter_lines.return_value = [
                "data: " + json.dumps(dict(model=PRO, usage=COUNTERS))
            ]
            with self.assertRaisesRegex(opencode.RunError, "MODEL_MISMATCH"):
                opencode.relay(settings, channel, payload, usage, reserve)
            usage.assert_called_with(
                metering.normalize(COUNTERS), call_id="fourth", mismatch=True
            )

    def test_http_error_with_usage_never_retries_or_assumes_the_returned_model(self):
        with patch.object(opencode.httpx, "Client") as client:
            stream = client.return_value.__enter__.return_value.stream
            response = stream.return_value.__enter__.return_value
            response.status_code = 503
            response.read.return_value = json.dumps(dict(usage=COUNTERS)).encode()
            usage = Mock()
            reserve = Mock(return_value="attempt")
            with self.assertRaisesRegex(opencode.RunError, "MODEL_UNAVAILABLE"):
                opencode.relay(
                    LLMSettings("http://localhost", "test", FLASH),
                    Mock(),
                    dict(model=FLASH, messages=[], stream=True),
                    usage,
                    reserve,
                )
            reserve.assert_called_once()
            usage.assert_called_once_with(
                metering.normalize(COUNTERS), call_id="attempt", mismatch=True
            )

    def test_transport_error_after_a_usage_frame_does_not_imply_a_model(self):
        for model in (None, PRO, FLASH):

            def dropped():
                row = dict(usage=COUNTERS)
                if model:
                    row["model"] = model
                yield "data: " + json.dumps(row)
                raise httpx.ReadError("connection lost")

            with patch.object(opencode.httpx, "Client") as client:
                stream = client.return_value.__enter__.return_value.stream
                response = stream.return_value.__enter__.return_value
                response.status_code = 200
                response.iter_lines.side_effect = dropped
                usage = Mock()
                with self.assertRaises(httpx.ReadError):
                    opencode.relay(
                        LLMSettings("http://localhost", "test", FLASH),
                        Mock(),
                        dict(model=FLASH, messages=[], stream=True),
                        usage,
                        Mock(return_value="request"),
                    )
                usage.assert_called_once_with(
                    metering.normalize(COUNTERS),
                    call_id="request",
                    mismatch=model != FLASH,
                )

    def test_trial_http_errors_retain_counters_without_assuming_model_identity(self):
        for model in (None, PRO, FLASH):
            for code in (200, 400, 503):
                reply = dict(error=dict(code="context_length_exceeded"), usage=COUNTERS)
                if model:
                    reply["model"] = model
                client = LLMClient(
                    LLMSettings("http://localhost", "test", FLASH),
                    transport=httpx.MockTransport(
                        lambda _: httpx.Response(code, json=reply)
                    ),
                )
                meter = Mock()
                meter.reserve.return_value = "trial"
                resources = SimpleNamespace(authoring_trial=True, trial_meter=meter)
                payload = dict(model=FLASH, max_tokens=256, messages=[])
                with self.assertRaises(LLMError):
                    four_worker._complete(resources, "sid", "trial", client, payload)
                meter.meter.assert_called_once()
                self.assertEqual(
                    meter.meter.call_args.kwargs,
                    dict(call_id="trial", mismatch=model != FLASH),
                )
                self.assertEqual(
                    metering.normalize(meter.meter.call_args.args[0]),
                    metering.normalize(COUNTERS),
                )

    def test_interim_stream_counts_are_neither_summed_nor_final_on_disconnect(self):
        def frame(size, finish=None):
            return "data: " + json.dumps(
                dict(
                    model=HELIUM,
                    usage={**COUNTERS, "completion_tokens": size},
                    choices=[dict(delta={}, finish_reason=finish)],
                )
            )

        for ending in ([], [frame(30, "stop")], [frame(30), "data: [DONE]"]):
            receipt = dict(actual={}, mismatch=False)
            source = Mock()
            source.iter_lines.return_value = [frame(1), frame(5), *ending]
            if ending:
                opencode._receive(source, Mock(), HELIUM, receipt, {})
                self.assertEqual(receipt["actual"], metering.normalize(COUNTERS))
            else:
                with self.assertRaisesRegex(opencode.RunError, "MODEL_USAGE"):
                    opencode._receive(source, Mock(), HELIUM, receipt, {})
                self.assertNotIn("completion_tokens", receipt["actual"])
                self.assertEqual(receipt["actual"]["prompt_tokens"], 100)
        receipt = dict(actual={}, mismatch=False, require_model=True)
        source.iter_lines.return_value = ["data: " + json.dumps(dict(usage=COUNTERS))]
        with self.assertRaisesRegex(opencode.RunError, "MODEL_MISMATCH"):
            opencode._receive(source, Mock(), FLASH, receipt, {})
        self.assertTrue(receipt["mismatch"])
        channel = Mock()
        channel.check.side_effect = jobs.Stale()
        receipt = dict(actual={}, mismatch=False, require_model=True)
        with self.assertRaises(jobs.Stale):
            opencode._receive(source, channel, FLASH, receipt, {})
        self.assertTrue(receipt["mismatch"])

    def test_trial_cost_only_with_trial_permit_and_includes_provider_errors(self):
        meter = Mock()
        meter.reserve.return_value = "call"
        resources = SimpleNamespace(trial_meter=meter)
        client = Mock(complete=AsyncMock(return_value={"usage": COUNTERS}))
        payload = dict(model=FLASH, max_tokens=8192)
        four_worker._complete(resources, "sid", "trial", client, payload)
        meter.reserve.assert_not_called()
        resources.authoring_trial = object()
        client.complete.side_effect = LLMError(503, "unavailable", usage=COUNTERS)
        with self.assertRaises(LLMError):
            four_worker._complete(resources, "sid", "process", client, payload)
        meter.meter.assert_called_once_with(COUNTERS, call_id="call", mismatch=False)
        self.assertEqual(meter.reserve.call_args.kwargs["phase"], "process")
        error = error_receipt(
            LLMError(500, "invalid"),
            dict(
                usage=dict(
                    prompt_tokens=100,
                    completion_tokens=30,
                    prompt_tokens_details={"cached_tokens": 70, "other": "private"},
                    completion_tokens_details={
                        "reasoning_tokens": 20,
                        "text": "private",
                    },
                )
            ),
        )
        client.complete.side_effect = error
        with self.assertRaises(LLMError):
            four_worker._complete(resources, "sid", "trial", client, payload)
        self.assertNotIn("private", str(meter.meter.call_args))
        self.assertEqual(
            metering.normalize(meter.meter.call_args.args[0]),
            dict(**metering.normalize(COUNTERS), reasoning_tokens=20),
        )
        self.assertNotIn("prompt_tokens_details", error.usage)


@unittest.skipUnless(
    os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1", "requires isolated PostgreSQL"
)
class ModelChoiceTests(unittest.TestCase):
    def setUp(self):
        case = self.case = studio.StudioTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.client, self.q, self.factory = case.client, case.q, case.factory
        self.enterContext(
            patch.dict(
                os.environ,
                {"VIBEEVAL_AUTHORING_MODELS": ",".join((FLASH, PRO, HELIUM))},
            )
        )

    def task(self):
        return self.client.get(self.case.t + "/studio").raise_for_status().json()

    def choose(self, detail, model, effort, **extra):
        return self.client.post(
            self.q + "/model",
            json=dict(
                revision=detail["revision"],
                model_version=detail["choice"]["version"],
                choice=dict(model=model, effort=effort, **extra),
            ),
        )

    def start(self, detail, action="plan", **kw):
        return self.client.post(
            self.q + "/runs",
            json=dict(
                revision=detail["revision"],
                model_version=detail["choice"]["version"],
                action=action,
                request_key=studio.key(),
                **kw,
            ),
        )

    def test_provider_scope_conflicts_unknown_options_and_owner(self):
        first = self.case.create()
        self.assertEqual(first["choice"]["model"], FLASH)
        self.assertEqual(first["choice"]["effort"], "none")
        self.assertEqual(
            self.case.peer.post(
                self.q + "/model",
                json=dict(
                    revision=1, model_version=0, choice=dict(model=PRO, effort="low")
                ),
            ).status_code,
            404,
        )
        for model, effort, extra in [
            (HELIUM, "none", {}),
            (HELIUM, "low", {}),
            (PRO, "medium", {}),
            ("other", "max", {}),
            (PRO, "high", dict(base_url="https://wrong")),
        ]:
            self.assertEqual(
                self.choose(first, model, effort, **extra).status_code, 422
            )
        new = (
            self.choose(first, HELIUM, "low", allow_aihubmix=True)
            .raise_for_status()
            .json()
        )
        self.assertEqual(new["digest"], first["digest"])
        self.assertEqual(new["revision"], first["revision"])
        self.assertTrue(new["choice"]["allow_aihubmix"])
        self.assertEqual(self.start(first).status_code, 409)
        self.assertEqual(self.choose(first, PRO, "low").status_code, 409)
        self.assertEqual(
            self.client.post(
                self.q + "/runs",
                json=dict(revision=1, action="plan", request_key=studio.key()),
            ).status_code,
            409,
        )
        change = dict(
            request_key=studio.key(),
            revision=1,
            selection=dict(
                source_id=self.case.source["id"], files=list(studio.FILES), consent=True
            ),
        )
        stale = dict(change, choice=dict(model=FLASH, effort="none"), model_version=0)
        self.assertEqual(self.client.patch(self.q, json=stale).status_code, 409)
        changed = self.client.patch(self.q, json=change).raise_for_status().json()
        self.assertFalse(changed["choice"]["allow_aihubmix"])
        self.assertEqual(self.start(changed).status_code, 409)
        with patch.dict(os.environ, {"VIBEEVAL_AUTHORING_MODELS": FLASH}):
            self.assertFalse(self.client.get(self.q).json()["choice"]["available"])
            self.assertEqual(self.start(changed).status_code, 409)
        deep = self.choose(changed, PRO, "high").raise_for_status().json()
        self.start(deep).raise_for_status()
        self.assertEqual(self.choose(deep, FLASH, "none").status_code, 409)
        lease = jobs.claim(self.factory)
        member = agent.Agent(lease, None, agent.inputs(lease))
        self.assertEqual(member.model_for("author"), PRO)
        self.assertEqual(member.model_for("final"), PRO)
        self.assertEqual(member.effort, "high")
        self.assertEqual(self.task()["active"]["profile"]["model"], PRO)
        lease.fail("MODEL_LIMIT")

    def test_create_resume_reprice_deduplicate_after_cancel_and_multi_item(self):
        self.case.body.update(choice=dict(model=PRO, effort="low"))
        detail = self.case.create()
        self.assertEqual(detail["choice"], self.case.create()["choice"])
        self.start(detail).raise_for_status()
        first = jobs.claim(self.factory)
        call = first.reserve(2000, 8192, model=PRO, effort="low")
        self.assertEqual(self.task()["fees"]["total"]["pending"], 1)
        self.assertEqual(self.task()["fees"]["total"]["amounts"], {})
        self.client.post(self.q + "/runs/" + first.id + "/cancel").raise_for_status()
        held = self.task()["fees"]["total"]
        self.assertEqual(held["unknown"], 1)
        self.assertEqual(
            (held["unresolved_input"], held["unresolved_output"]), (2000, 8192)
        )
        self.assertEqual((held["reserved_input"], held["reserved_output"]), (0, 0))
        self.assertFalse(held["amounts"])
        first.meter(COUNTERS, call_id=call)
        first.meter(COUNTERS, call_id=call)
        with self.assertRaises(opencode.RunError):
            first.meter({**COUNTERS, "completion_tokens": 6}, call_id=call)
        with self.assertRaises(jobs.Stale):
            first.save(result=True)
        priced = self.task()["fees"]["total"]
        self.assertEqual((priced["requests"], priced["priced"]), (1, 1))
        self.assertEqual(
            (priced["unresolved_input"], priced["unresolved_output"]), (0, 0)
        )
        with patch.object(pricing, "rates", return_value=None):
            self.assertEqual(priced, self.task()["fees"]["total"])
        added = (
            self.client.post(
                self.case.t + "/drafts", json=self.case.form(self.case.source)
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(added["choice"]["model"], FLASH)
        self.client.post(
            self.case.t + "/drafts/q2/runs",
            json=dict(revision=1, action="plan", request_key=studio.key()),
        ).raise_for_status()
        nxt = jobs.claim(self.factory)
        ids = [nxt.reserve(2000, 8192, model=FLASH) for _ in range(2)]
        nxt.meter(COUNTERS, call_id=ids[1])
        nxt.meter({}, call_id=ids[0])
        fees = self.task()["fees"]
        self.assertEqual(fees["items"]["q1"], priced)
        self.assertEqual(fees["items"]["q2"]["unknown"], 1)
        self.assertEqual(fees["total"]["requests"], 3)
        self.assertEqual(fees["total"]["input"], 200)
        self.assertNotIn("upstream", str(fees))
        self.assertNotIn("exchange", str(fees))

    def test_resume_and_automatic_followup_use_frozen_choice(self):
        _, check, _ = self.case.start_repairs()
        check.fail("MODEL_QUOTA")
        draft = self.client.get(self.q).raise_for_status().json()
        selected = self.choose(draft, PRO, "max").raise_for_status().json()
        resumed = (
            self.start(selected, "validate", resume_id=check.id)
            .raise_for_status()
            .json()
        )
        config = resumed["profile"]
        self.assertEqual(config["model"], PRO)
        self.assertEqual(config["effort"], "max")
        lease = jobs.claim(self.factory)
        lease.fail("INTERRUPTED")
        self.assertEqual(
            self.start(selected, "validate", resume_id=lease.id)
            .raise_for_status()
            .json()["profile"],
            config,
        )
        second = jobs.claim(self.factory)
        with second.transaction() as (db, job, row):
            second.complete(db, job)
            records.follow_up(db, row, job, "draft", question=2)
        child = jobs.claim(self.factory)
        material = agent.inputs(child)
        self.assertEqual(material.checkpoint["profile"], config)
        for role in (
            "author",
            "preliminary",
            "blind",
            "solve",
            "audit2",
            "final",
            "reconcile",
        ):
            self.assertEqual(agent.Agent(child, None, material).model_for(role), PRO)
        with patch.dict(os.environ, {"VIBEEVAL_AUTHORING_MODELS": FLASH}):
            with self.assertRaisesRegex(opencode.RunError, "MODEL_CONFIGURATION"):
                agent.Agent(child, None, material)
