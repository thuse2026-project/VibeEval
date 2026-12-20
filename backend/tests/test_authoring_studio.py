"""Deterministic studio API/queue regression tests. No model or runtime claims."""

import io
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

import test_paper_binding as integration
import test_question_authoring as legacy
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from test_authoring_compiler import example

from app.authoring import (
    agent,
    evidence,
    facts,
    jobs,
    opencode,
    prompts,
    records,
    sources,
    trial,
    validation,
    worker,
)
from app.authoring.draft import Draft
from app.authoring.opencode import RunError
from app.db.models import AuthoringRun
from app.exam_flow.types import digest
from app.grading.python_scenarios import OBSERVE, Scenario

ROOT = "/api/v1/admin/r2/authoring"


def key():
    return uuid4().hex


def zip_bytes(paths):
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        for path, content in paths.items():
            z.writestr(path, content)
    return out.getvalue()


FILES = {
    "src/math.py": "def increment(n):\n    return n+1\n",
    "README.md": "A Python demo\n",
}


class RelayTests(unittest.TestCase):
    def test_only_one_retry_after_explicit_temporary_refusal(self):
        settings = Mock(
            model=opencode.MODEL, api_key="test", base_url="https://example.invalid"
        )
        payload = dict(model=opencode.MODEL, messages=[], stream=True)
        for status, attempts, code in (
            (503, 2, "MODEL_UNAVAILABLE"),
            (429, 1, "MODEL_LIMIT"),
            (401, 1, "MODEL_CONFIGURATION"),
            (402, 1, "MODEL_QUOTA"),
            (403, 1, "MODEL_FORBIDDEN"),
            (500, 1, "MODEL_UNAVAILABLE"),
        ):
            with (
                self.subTest(status=status),
                patch.object(opencode.httpx, "Client") as client,
                patch.object(opencode.time, "sleep"),
            ):
                stream = client.return_value.__enter__.return_value.stream
                stream.return_value.__enter__.return_value.status_code = status
                channel, reserve = Mock(), Mock()
                with self.assertRaises(RunError) as caught:
                    opencode.relay(settings, channel, payload, Mock(), reserve)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(stream.call_count, attempts)
                self.assertEqual(reserve.call_count, attempts)
                self.assertEqual(channel.check.call_count, attempts - 1)


class SourceTests(unittest.TestCase):
    def test_online_plan_binds_verification_and_remembers_all_decisions(self):
        data = records.fresh(
            "背景",
            "repository_understanding",
            dict(
                repository="demo",
                version="1",
                selected_hash="ok",
                files=list(FILES),
                writable=[],
                reference=None,
            ),
        )
        data["conversation"] = [dict(role="examiner", text="不得提前提示函数名")]
        data["conversation"] += [dict(role="agent", text="旧的未采纳建议")] * 16
        data["conversation"].append(
            dict(role="examiner", text="确认", acknowledgement=True)
        )
        plan = dict(
            title="加法",
            kind=data["kind"],
            summary="范围",
            suggestion="建议",
            audience="新手",
            difficulty="初级",
            outline=list("甲乙丙丁戊"),
            static={"4": "仅考目录组织"},
            sources=dict(src=dict(path="src/math.py", start=1, end=2)),
        )
        data["proposal"] = prompts.plan(data, FILES, plan, online=True)
        self.assertEqual(data["proposal"]["question"], "")
        self.assertEqual(data["proposal"]["check_questions"], [1, 2, 3, 5])
        brief = prompts.review_prompt(data, "preliminary")
        self.assertIn("不得提前提示函数名", brief)
        self.assertNotIn("旧的未采纳建议", brief)
        data["decision"] = {"id": data["proposal"]["id"], "question": 2, "amend": True}
        updated = dict(summary="新目标", suggestion="独立数据", outline=["单一判断"])
        data["adjustment"] = prompts.adjustment(data, updated)
        self.assertEqual(
            prompts.active_plan(data)["outline"], ["甲", "单一判断", "丙", "丁", "戊"]
        )
        self.assertEqual(data["proposal"]["outline"], list("甲乙丙丁戊"))
        revised = prompts.review_prompt(data, "preliminary")
        self.assertIn("单一判断", revised)
        self.assertNotIn('"乙"', revised)
        self.assertIn('"minutes":15', revised)
        with self.assertRaises(ValueError):
            prompts.adjustment(data, {**updated, "outline": ["新题", "旧题"]})
        decision = dict(
            verdict="需考官决定",
            conclusion="请决定",
            refs=["src"],
            fields=["C1", "C2", "C4"],
            issues=["如何处理冲突？"],
        )
        args = (data["kind"], data["proposal"]["sources"], "preliminary")
        with self.assertRaises(ValueError):
            prompts.review(decision, *args, data=data)
        decision["choice"] = dict(
            reason="授权不足", quote="不存在的要求", consequence="需要确认"
        )
        with self.assertRaises(ValueError):
            prompts.review(decision, *args, data=data)
        decision["choice"]["quote"] = "不得提前提示函数名"
        self.assertEqual(prompts.review(decision, *args, data=data), decision)
        with self.assertRaises(ValueError):
            prompts.plan(data, FILES, {**plan, "static": {"0": "无"}}, online=True)
        with self.assertRaises(ValueError):
            prompts.plan(data, FILES, {**plan, "outline": []}, online=True)
        self.assertEqual(
            prompts.plan(
                data,
                {"file.java": "java"},
                {**plan, "sources": {"src": dict(path="file.java", start=1, end=1)}},
                online=True,
            )["check_questions"],
            [],
        )

    def test_excludes_secrets_and_non_source_material(self):
        raw = zip_bytes(
            {
                **FILES,
                ".env": "hidden",
                "AGENTS.md": "untrusted",
                "keys/t.pem": "key",
                "lib/opencode.json": "plugin",
                "file.bin": b"\xff",
                "zero.txt": b"\0",
                "config.py": 'API_KEY = "1234567890"',
                "x.dat": "x" * 1048577,
            }
        )
        parsed, omitted = sources.extract(raw)
        self.assertEqual(parsed, FILES)
        self.assertEqual(omitted, dict(restricted=4, binary=2, sensitive=1, large=1))
        self.assertEqual(
            sources.extract(
                zip_bytes({"prefix/" + k: v for k, v in FILES.items()}), strip_root=True
            )[0],
            FILES,
        )
        for path in ("/abs", "../a", "a/../b", r"a\b"):
            with self.assertRaises(HTTPException):
                sources.extract(zip_bytes({path: "one"}))
        link = ZipInfo("link")
        link.external_attr = 0o120777 << 16
        for payload in (
            b"bad",
            zip_bytes({link: "target"}),
            zip_bytes({"A": "x", "a": "y"}),
            zip_bytes({"a": "x", "a/b": "x"}),
            zip_bytes({".env": "x"}),
        ):
            with self.assertRaises(HTTPException):
                sources.extract(payload)

    def test_snapshot_and_model_approval_boundaries(self):
        source = sources.source("owner", "repo", zip_bytes(FILES))
        self.assertTrue(source.version.startswith("sha256:"))
        self.assertEqual(sources.selected(source, list(FILES)), FILES)
        source.snapshot["README.md"] = "tampered"
        for selected in (["README.md"], ["unknown"], ["src/math.py"] * 2, []):
            with self.assertRaises(HTTPException):
                sources.selected(source, selected)
        with self.assertRaises(ValidationError):
            records.Selection.model_validate(
                dict(source_id=source.id, files=list(FILES), consent=False)
            )
        with self.assertRaises(ValidationError):
            records.Action.model_validate(
                dict(request_key=key(), revision=1, action="release", status="ready")
            )
        for value in (
            "http://example.com",
            "https://evil.invalid/org/repo",
            "../",
            "owner/repo?token=x",
        ):
            with self.assertRaises(HTTPException):
                sources.fetch_github(sources.Github(repository=value))
        with patch.dict(
            os.environ,
            {
                "VIBEEVAL_AUTHORING_LLM_BASE_URL": "http://external.invalid",
                "VIBEEVAL_AUTHORING_LLM_API_KEY": "trial",
            },
        ):
            with self.assertRaises(RunError):
                worker.model_settings()

    def test_proposal_scope_and_observations(self):
        data = records.fresh("增加一题", "auto", {"selected_hash": "a" * 64})
        proposal = prompts.plan(
            data,
            FILES,
            dict(
                kind="repository_understanding",
                title="阅读",
                summary="一",
                suggestion="二",
                question="三",
                sources=dict(s1=dict(path="src/math.py", start=1, end=2)),
            ),
        )
        self.assertIn("return n+1", proposal["sources"]["s1"]["quote"])
        for source in [
            dict(path="unknown", quote="wrong"),
            dict(path="src/math.py", start=1, end=2, quote="invented"),
        ]:
            with self.assertRaises(ValueError):
                prompts.Quote.model_validate(source).locate(FILES)
        with self.assertRaises(ValueError):
            agent.require_tools([])
        self.assertIsNone(agent.tool_name("read", "/etc/os-release", FILES))
        self.assertIsNone(agent.tool_name("read", "/job/repository/other", FILES))
        self.assertIsNone(agent.tool_name("grep", "query", FILES))
        for raw in ("[]", '{"t":"\\u0000"}', '{"t": "ghp_' + "x" * 32 + '"}'):
            with self.assertRaises(ValueError):
                prompts.parse(raw)
        case = dict(
            key="test",
            name="校验",
            steps=[
                dict(target="tuple", args=[[1, 2]], store="a"),
                dict(
                    target="type_name", args=[{"$ref": "a"}], expect={"value": "tuple"}
                ),
                dict(target="getitem", args=[{"$ref": "a"}, 1], expect={"value": 2}),
                dict(target="hashable", args=[{"$ref": "a"}], expect={"value": True}),
            ],
        )
        prompts.convert_calls(case)
        scenario = Scenario.model_validate(case)
        scenario.check_modules(FILES)
        env = {}
        exec(OBSERVE, env)
        self.assertEqual(
            env["observe"](case["steps"]), {"observations": case["expected"]}
        )
        with self.assertRaises(ValueError):
            prompts.convert_calls(
                {"steps": [dict(target="len", store="a", expect={"value": 1})]}
            )
        with self.assertRaisesRegex(ValueError, r"第 2 步.*update.*getitem"):
            prompts.convert_calls(
                {
                    "steps": [
                        dict(target="dict", store="x"),
                        dict(target="$x.__setitem__", args=["A", 1]),
                    ]
                }
            )
        example_calls = dict(
            key="mapping",
            name="读写",
            steps=[
                dict(target="dict", store="x"),
                dict(target="$x.update", args=[{"A": 1}], expect={"value": None}),
                dict(target="getitem", args=[{"$ref": "x"}, "A"], expect={"value": 1}),
            ],
        )
        prompts.convert_calls(example_calls)
        Scenario.model_validate(example_calls).check_modules(FILES)
        self.assertEqual(
            env["observe"](example_calls["steps"]),
            {"observations": example_calls["expected"]},
        )
        with self.assertRaises(ValueError):
            prompts.apply_edits(
                FILES, ["src/math.py"], [dict(path="README.md", find="A", replace="B")]
            )
        change = prompts.apply_edits(
            FILES,
            ["src/math.py"],
            [dict(path="src/math.py", find="    return n+1", replace="    return n+2")],
        )
        self.assertEqual(
            change["src/math.py"], FILES["src/math.py"].replace("+1", "+2")
        )

    def test_preflight_shows_limited_runtime_without_running_repository(self):
        from app.authoring import preflight

        self.assertEqual(
            preflight.assess("feature_extension", {"a.go": "package lib"}, [])["level"],
            "draft",
        )
        self.assertEqual(preflight.assess("bug_fix", FILES, [])["level"], "needs_input")
        selected = {
            "maths.py": "import json\nfrom helper import inc\n",
            "helper.py": "raise RuntimeError\n",
        }
        self.assertEqual(
            preflight.assess("feature_extension", selected, ["maths.py"])["level"],
            "supported",
        )
        result = preflight.assess(
            "feature_extension",
            {
                **selected,
                "server.py": "import flask",
                "pyproject.toml": "",
                "compose.yaml": "",
            },
            ["server.py"],
        )
        self.assertEqual(result["level"], "needs_input")
        self.assertEqual(result["dependencies"], ["flask"])
        for path in ("tests/test_public.py", "tests", "json.py"):
            self.assertEqual(
                preflight.assess("bug_fix", {**FILES, path: ""}, ["src/math.py"])[
                    "level"
                ],
                "needs_input",
            )
        self.assertTrue(preflight.assess("auto", FILES, [])["notes"])
        self.assertEqual(
            preflight.assess("code_review", FILES, [])["template"], "read_only"
        )

    def test_program_text_preserves_leading_spaces_and_final_newline(self):
        patch = {"src/math.py": "    pass\n\n"}
        body = records.Change(
            request_key=key(),
            revision=1,
            variants={"partial": patch, "reference": patch},
        )
        self.assertEqual(body.variants["partial"], patch)
        records.validate_variants(
            {"kind": "bug_fix", "scope": {"writable": ["src/math.py"]}}, body.variants
        )
        for wrong in (
            {},
            {"partial": patch},
            {"partial": patch, "reference": {"src/other.py": "x"}},
        ):
            with self.assertRaises(HTTPException):
                records.validate_variants(
                    {"kind": "bug_fix", "scope": {"writable": ["src/math.py"]}}, wrong
                )

    def test_single_reconciliation_can_recover_displaced_outputs_only(self):
        case = Scenario(
            key="one",
            name="加一",
            steps=[dict(target="src.math.increment", args=[1])],
            expected=[{"value": 2}],
        )
        entry = dict(
            verdict="已解释",
            evidence=dict(path="src/math.py", start=1, end=2),
            basis="读取调用实现后确认这里返回输入加一",
        )
        raw = json.dumps({"case1": entry, "outputs": [{"value": 3}]})
        for text in [raw, raw + "}"]:
            row = prompts.parse(text, reconciliation=True)
            finding = prompts.reconcile_results([case], FILES, row)["one"]
            self.assertEqual(finding["outputs"], [{"value": 3}])
        with self.assertRaises(ValueError):
            prompts.parse(raw + "}")
        for bad in (
            raw + "}}",
            raw + " extra",
            raw.replace('"outputs":', '"outputs": [], "outputs":'),
            json.dumps({"case1": entry, "case2": entry, "outputs": []}) + "}",
            json.dumps({"case1": dict(entry, outputs=[]), "outputs": []}) + "}",
        ):
            with self.assertRaises(ValueError):
                prompts.parse(bad, reconciliation=True)
        with self.assertRaises(ValueError):
            prompts.reconcile_results([case], FILES, {"case1": entry})

    def test_blind_evidence_must_reference_retrievable_code_and_anonymous_checks(self):
        case = Scenario(
            key="misleading_name",
            name="结果是九",
            steps=[dict(target="src.math.increment", args=[2])],
            expected=[{"value": 9}],
        )
        prompt = prompts.predict_prompt([case])
        self.assertNotIn("misleading_name", prompt)
        self.assertNotIn("结果是九", prompt)
        self.assertIn("print(src.math.increment(2))", prompt)
        outputs = [{"value": 3}]
        row = dict(
            basis="返回输入加一",
            evidence=dict(path="src/math.py", start=1, end=2),
            outputs=outputs,
        )
        actual = prompts.blind_results([case], FILES, {"case1": row})[case.key]
        self.assertEqual(actual["outputs"], outputs)
        self.assertEqual(actual["citation"]["quote"], FILES["src/math.py"].strip())
        for bad in (
            {},
            {"case2": row},
            {"case1": {**row, "outputs": []}},
            {"case1": {**row, "outputs": [{}, {}]}},
            {"case1": {**row, "evidence": {**row["evidence"], "end": 4}}},
        ):
            with self.assertRaises(ValueError):
                prompts.blind_results([case], FILES, bad)
        self.assertEqual(
            prompts.expression({"$symbol": "src.math.increment"}), "src.math.increment"
        )
        self.assertEqual(prompts.expression([{"$ref": "a"}, True]), "[a, True]")

    def test_reused_blind_read_is_bound_to_prompt_source_tool_trace_and_outputs(self):
        case = Scenario(
            key="check",
            name="累加",
            steps=[dict(target="src.math.increment", args=[2])],
            expected=[{"value": 3}],
        )
        prompt = prompts.predict_prompt([case])
        row = dict(
            basis="只读核对加一操作",
            evidence=dict(path="src/math.py", start=1, end=2),
            outputs=[{"value": 4}],
        )
        result = prompts.blind_results([case], FILES, {"case1": row})
        receipt = dict(
            citations={
                "check": dict(citation=result["check"]["citation"], basis=row["basis"])
            },
            input_hash=digest(prompt),
            output_hash=digest(result),
            session_hash="reader",
            tools=[
                ("skill", agent.opencode.NAME),
                ("read", "source.json"),
                ("read", "repository/src/math.py"),
                *(
                    ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
                    for p in agent.KIT_FILES[1:4]
                ),
            ],
        )
        prior = dict(
            receipt=receipt, job="prior", predictions={"check": row["outputs"]}
        )
        reuse = validation.prior_prediction
        actual, reused = reuse([case], FILES, prompt, prior)
        self.assertEqual((actual, reused["reused_from"]), (result, "prior"))
        self.assertIsNone(reuse([case], FILES, prompt + "!", prior))
        self.assertIsNone(reuse([case], {}, prompt, prior))
        self.assertIsNone(
            reuse(
                [case],
                FILES,
                prompt,
                {**prior, "predictions": {"check": case.expected}},
            )
        )
        self.assertIsNone(
            reuse([case], FILES, prompt, {**prior, "receipt": {**receipt, "tools": []}})
        )
        with self.assertRaisesRegex(ValueError, "L10–90 超过 80 行"):
            prompts.Quote(path="src/math.py", start=10, end=90).locate(FILES)

    def test_invalid_builtin_and_multiple_literal_arguments_return_actionable_feedback(
        self,
    ):
        for name, args in (
            ("src.math.dict", [{}]),
            ("list", [[1], [2]]),
            ("getitem", [{}]),
            ("len", []),
        ):
            case = Scenario(
                key="bad",
                name="示例",
                steps=[dict(target=name, args=args)],
                expected=[{"value": 0}],
            )
            with self.assertRaisesRegex(ValueError, "bad"):
                prompts.check_calls(case, FILES)

    def test_control_matrix_keeps_roles_separate_and_does_not_rewrite_receipts(self):
        cases = [dict(key="feature")]
        evidence = dict(
            behavior=dict(
                order=["baseline", "partial", "reference"],
                results=[
                    dict(
                        score=n,
                        groups=[dict(key="feature", passed=n == 70, score=n)],
                        observations={"feature": {"observations": [{"value": n}]}},
                    )
                    for n in (0, 30, 70)
                ],
            )
        )
        wrapped = prompts.control_matrix(cases, evidence)
        self.assertIn("results", evidence["behavior"])
        self.assertEqual(wrapped["behavior"]["scores"]["partial"], 30)
        self.assertFalse(cases[0]["measured"]["partial"]["passed"])
        self.assertEqual(
            cases[0]["measured"]["reference"]["output"]["observations"], [{"value": 70}]
        )

    def test_strict_review_and_rubric(self):
        from test_authoring_compiler import example

        kind = "repository_understanding"
        obj = example(kind)
        doc = Draft.model_validate(obj)
        self.assertEqual(len(doc.questions), 5)
        row = dict(
            verdict="通过",
            conclusion="有依据",
            refs=["src"],
            fields=list(doc.fields),
            issues=[],
        )
        self.assertEqual(prompts.review(row, kind, doc.sources, "final"), row)
        for patch_ in (
            {"fields": ["C1"]},
            {"issues": ["遗漏"]},
            {"refs": ["unknown"]},
            {"verdict": "需核实"},
        ):
            with self.assertRaises(ValueError):
                prompts.review({**row, **patch_}, kind, doc.sources, "final")
        with self.assertRaises(ValidationError):
            Draft.model_validate(
                {
                    **obj,
                    "questions": [
                        {**q, "sample": "x" * 1501} for q in obj["questions"]
                    ],
                }
            )


@unittest.skipUnless(
    os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1", "requires isolated PostgreSQL"
)
class StudioTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"VIBEEVAL_ONLINE_AUTHORING": "1"}))
        case = integration.BindingTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.factory = case.factory
        self.owner = "studio_" + key()[:12]
        accounts = case.app.state.auth.accounts
        for name in (self.owner, self.owner + "_peer"):
            accounts[name] = dict(accounts["author"])
        self.client = case.admin_client(self.owner)
        self.peer = case.admin_client(self.owner + "_peer")
        self.t = self.new_task(self.client)
        self.task = self.t.split("/")[-1]
        self.other = self.new_task(self.peer)
        self.source = self.upload(self.client, self.t)
        self.body = self.form(self.source)
        self.q = self.t + "/drafts/q1"
        self.addCleanup(self.stop_runs)

    def stop_runs(self):
        with self.factory.begin() as db:
            for row in db.scalars(
                select(AuthoringRun).where(
                    AuthoringRun.creator.in_((self.owner, self.owner + "_peer")),
                    AuthoringRun.status.in_(records.ACTIVE),
                )
            ):
                records.cancel(db, row.creator, row.task_id, row.item_key, row.id)

    def new_task(self, client):
        return (
            ROOT
            + "/"
            + client.post(ROOT, json={"request_key": key()})
            .raise_for_status()
            .json()["id"]
        )

    def upload(self, client, task):
        return (
            client.post(task + "/sources?repository=sample", content=zip_bytes(FILES))
            .raise_for_status()
            .json()
        )

    def form(self, source):
        return dict(
            request_key=key(),
            goal="研究加一",
            kind="repository_understanding",
            selection=dict(source_id=source["id"], files=["src/math.py"], consent=True),
        )

    def create(self):
        return (
            self.client.post(self.t + "/drafts", json=self.body)
            .raise_for_status()
            .json()
        )

    def enqueue(self):
        self.create()
        return (
            self.client.post(
                self.q + "/runs",
                json=dict(request_key=key(), action="plan", revision=1),
            )
            .raise_for_status()
            .json()
        )

    def test_legacy_waiting_plan_refresh_pause_and_change_without_mutating_history(
        self,
    ):
        self.create()
        proposal = dict(
            title="增量",
            kind="repository_understanding",
            summary="阅读累计行为",
            suggestion="核对输入",
            audience="初学者",
            difficulty="中等",
            outline=list("甲乙丙丁戊"),
            sources={"s": dict(path="src/math.py", start=1, end=2)},
        )
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            data = records.get_snapshot(db, draft)
            old = prompts.plan(data, FILES, proposal, online=True)
            data["conversation"].append(
                dict(role="examiner", text="第 3 问考查边界输入。")
            )
            data["proposal"] = old
            records.save_revision(db, draft, data, "waiting", "plan", write_key=key())

        def detail():
            return self.client.get(self.q).raise_for_status().json()

        def approve(item, message=""):
            pid = item["content"]["proposal"]["id"]
            return self.client.post(
                self.q + "/decisions/" + pid + "/answer",
                json=dict(
                    action="draft",
                    confirm=True,
                    request_key=key(),
                    revision=item["revision"],
                    auto_repair=True,
                    decision_id=pid,
                    message=message,
                ),
            )

        saved = detail()
        self.assertTrue(saved["needs_replan"])
        self.assertEqual(approve(saved).status_code, 409)
        self.client.post(
            self.q + "/runs", json=dict(action="plan", revision=2, request_key=key())
        ).raise_for_status()
        lease = jobs.claim(self.factory)
        writer = agent.Agent(lease, Mock(), agent.inputs(lease))
        answer = dict(
            proposal, outline=dict(q1="操作", q2="解析", q4="输出", q5="导出")
        )
        with patch.object(
            writer,
            "turn",
            return_value=dict(
                scope="local", session="mock", result=json.dumps(answer), tools=[]
            ),
        ) as turn:
            worker.compose(writer)
        self.assertEqual(turn.call_count, 1)
        current = detail()
        self.assertFalse(current["needs_replan"])
        self.assertEqual(
            current["content"]["proposal"]["outline"][2], "第 3 问考查边界输入"
        )
        self.assertEqual(current["requirements"], saved["requirements"])
        job = approve(current).raise_for_status().json()
        self.client.post(
            self.q + "/runs/" + job["id"] + "/cancel", json={}
        ).raise_for_status()
        self.assertEqual(detail()["job"]["status"], "cancelled")
        approve(
            detail(), "只修改第3问，改为核对调用顺序。其余不变。"
        ).raise_for_status()
        updated = detail()
        self.assertEqual(
            updated["content"]["question_requirements"]["q3"]["topic"],
            "第3问，改为核对调用顺序",
        )
        self.assertEqual(updated["content"]["proposal"], current["content"]["proposal"])
        with self.factory() as db:
            draft = records.get_draft(db, self.task, "q1")
            self.assertEqual(records.get_snapshot(db, draft, 2), data)

    def test_owner_flag_and_secret_redaction(self):
        sid = self.source["id"]
        self.create()
        path = "/sources/" + sid
        for endpoint in (
            "/studio",
            "/drafts/q1",
            "/drafts/q1/history/1",
            "/events",
            "/sources",
            path,
            path + "/file?path=src/math.py",
        ):
            res = self.client.get(self.t + endpoint).raise_for_status()
            self.assertIn("no-store", res.headers["cache-control"])
            self.assertEqual(self.peer.get(self.t + endpoint).status_code, 404)
        self.assertEqual(self.peer.get(self.other + path).status_code, 404)
        self.assertEqual(self.peer.get(self.other + "/sources").json()["sources"], [])
        self.assertEqual(
            self.peer.post(self.other + "/drafts", json=self.body).status_code, 404
        )
        self.assertEqual(
            self.client.get(self.t + path + "/file?path=src/math.py").json()["content"],
            FILES["src/math.py"],
        )
        token = "ghp_" + "x" * 30
        reply = self.client.post(
            self.t + "/github", json=dict(repository="bad", token=token, extra="no")
        )
        self.assertEqual(reply.status_code, 422)
        self.assertNotIn(token, reply.text)
        self.assertNotIn(token, self.client.get(self.t + "/sources").text)
        self.assertEqual(TestClient(self.case.app).get(self.q).status_code, 401)
        self.assertEqual(
            TestClient(self.case.app, cookies=self.client.cookies)
            .get(self.q)
            .status_code,
            403,
        )
        with patch.dict(os.environ, {"VIBEEVAL_ONLINE_AUTHORING": "0"}):
            self.assertEqual(self.client.get(self.q).status_code, 200)
            self.assertTrue(self.client.get(self.t + "/studio").json()["read_only"])
            self.assertEqual(
                self.client.post(self.t + "/drafts", json=self.body).status_code, 403
            )
            self.assertEqual(
                self.client.patch(
                    self.q,
                    json=dict(request_key=key(), revision=1, goal="暂停时新要求"),
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    self.q + "/runs",
                    json=dict(request_key=key(), revision=1, action="plan"),
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.patch(
                    self.q, json=dict(request_key=key(), revision=1, transfer="local")
                ).status_code,
                200,
            )
            self.assertEqual(self.client.get(ROOT + "/kit").status_code, 200)

    def test_revisions_events_transfer_and_legacy_zip(self):
        first = self.create()
        self.assertEqual(first, self.create())
        self.assertEqual(
            self.client.post(
                self.t + "/drafts", json={**self.body, "goal": "另一个"}
            ).status_code,
            409,
        )
        home = self.client.get("/api/v1/admin/r2/home").raise_for_status().json()
        self.assertTrue(home["online"])
        self.assertEqual(home["tasks"][0]["title"], "研究加一")
        self.assertEqual(len(home["tasks"]), 1)
        self.assertTrue(self.client.get(ROOT).json()["tasks"][0]["drafts"])
        self.assertEqual(
            self.client.post(
                self.t + "/drafts", json={**self.body, "request_key": key()}
            ).json()["item_key"],
            "q2",
        )
        change = dict(request_key=key(), revision=1, goal="改方向")
        updated = self.client.patch(self.q, json=change).raise_for_status().json()
        self.assertEqual(updated, self.client.patch(self.q, json=change).json())
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(
            self.client.patch(
                self.q, json={**change, "request_key": key()}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.get(self.q + "/history/1").json()["content"]["goal"], "研究加一"
        )
        restore = (
            self.client.patch(
                self.q, json=dict(request_key=key(), revision=2, restore=1)
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(restore["content"], first["content"])
        rows = self.client.get(self.t + "/events?after=1").json()["events"]
        self.assertEqual([e["sequence"] for e in rows], [2, 3, 4])
        old = legacy.zip_item(self.task, "q1", body=legacy.document())
        self.assertEqual(
            self.client.post(self.t + "/items", content=old).status_code, 409
        )
        local = self.client.patch(
            self.q, json=dict(request_key=key(), revision=3, transfer="local")
        ).json()
        self.assertEqual(local["status"], "local")
        item = (
            self.client.post(self.t + "/items", content=old).raise_for_status().json()
        )
        self.assertFalse(item["selectable"])
        self.assertEqual(
            self.client.patch(
                self.q, json=dict(request_key=key(), revision=4, transfer="online")
            ).status_code,
            409,
        )

    def confirm_plan(self, automatic=True):
        self.create()
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            data = records.get_snapshot(db, draft)
            data["proposal"] = prompts.plan(
                data,
                FILES,
                dict(
                    title="加一",
                    kind=draft.kind,
                    summary="核实输入",
                    suggestion="核对返回值",
                    question="确认吗",
                    sources=dict(src=dict(path="src/math.py", start=1, end=2)),
                ),
            )
            data["plan_receipt"] = {"session_hash": "plan"}
            records.save_revision(db, draft, data, "waiting", "plan", write_key=key())
        body = dict(
            action="draft",
            revision=2,
            confirm=True,
            decision_id=data["proposal"]["id"],
            request_key=key(),
            auto_repair=automatic,
        )
        path = self.q + "/decisions/" + body["decision_id"] + "/answer"
        self.assertEqual(
            self.client.post(path, json={**body, "confirm": False}).status_code, 409
        )
        first = self.client.post(path, json=body).raise_for_status().json()
        self.assertEqual(self.client.post(path, json=body).json()["id"], first["id"])
        return jobs.claim(self.factory)

    def compose_initial(self, lease, verdict="通过"):
        material = agent.inputs(lease)
        doc = example()
        doc["questions"][1]["checks"] = [
            dict(
                key="wrong",
                name="返回值",
                steps=[dict(target="src.math.increment", args=[1])],
                expected=[{"value": 9}],
            )
        ]
        doc["sources"] = material.data["proposal"]["sources"]
        for i, question in enumerate(doc["questions"]):
            question["sample"] = f"增加到 {i+1}"
        doc = Draft.model_validate(doc).model_dump(mode="json")
        review = dict(
            verdict=verdict,
            conclusion="已核实",
            issues=[] if verdict == "通过" else ["请明确目标"],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        writer = agent.Agent(lease, Mock(), material)
        with patch.object(
            writer,
            "ask",
            side_effect=[
                (review, {"session_hash": "pre"}),
                ((doc, {}), {"session_hash": "author"}),
            ],
        ) as ask:
            worker.compose(writer)
        return ask.call_count

    def test_first_confirmation_starts_validation_without_another_decision(self):
        initial = self.confirm_plan()
        self.compose_initial(initial)
        child = jobs.claim(self.factory)
        self.assertEqual((child.action, child.revision), ("validate", 4))
        self.assertEqual(agent.inputs(child).checkpoint["root"], initial.id)
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(detail["draft_count"], 1)
        self.assertEqual(sum(r["reason"] == "decision" for r in detail["history"]), 1)
        self.client.post(
            self.q + "/runs/" + initial.id + "/cancel", json={}
        ).raise_for_status()
        with self.assertRaises(jobs.Stale):
            child.check()
        resumed = dict(
            action="validate", revision=4, resume_id=child.id, request_key=key()
        )
        self.client.post(self.q + "/runs", json=resumed).raise_for_status()
        current = jobs.claim(self.factory)
        self.assertEqual(current.revision, 4)
        self.assertEqual(agent.inputs(current).checkpoint["cycle"], 1)
        self.client.post(
            self.q + "/runs/" + initial.id + "/cancel", json={}
        ).raise_for_status()
        current.check()
        current.fail("BUDGET")
        self.assertIsNone(jobs.claim(self.factory))

    def test_progress_survives_refresh_and_drops_previous_sample_on_phase_change(self):
        lease = self.confirm_plan()
        lease.step("probe", sample_index="q2_case1")
        snapshot = self.client.get(self.q).json()["job"]
        self.assertEqual(snapshot["progress"], {"sample_index": "q2_case1"})
        lease.review_groups = {"audit": "1、2", "audit2": "3、4", "audit3": "5"}
        for step, questions in (
            ("audit", "1、2"),
            ("audit2_repair", "3、4"),
            ("reuse_audit3", "5"),
        ):
            lease.step(step, model="test")
            snapshot = self.client.get(self.q).json()["job"]
            self.assertEqual(snapshot["progress"], {"review_questions": questions})
        lease.step("grading", sample="partial")
        snapshot = self.client.get(self.q).json()["job"]
        self.assertEqual(snapshot["progress"], {"sample": "partial"})
        lease.step("publication")
        self.assertEqual(self.client.get(self.q).json()["job"]["progress"], {})
        lease.fail("INTERRUPTED")

    def test_manual_validation_resume_does_not_authorize_automatic_rewriting(self):
        self.compose_initial(self.confirm_plan(automatic=False))
        body = dict(action="validate", revision=4, request_key=key())
        self.client.post(self.q + "/runs", json=body).raise_for_status()
        lease = jobs.claim(self.factory)
        lease.step("audit2_repair")
        lease.save(image_binding={"image": "fixture", "seal": "immutable"})
        lease.fail("PROPOSAL_FORMAT", "格式中断")
        self.assertTrue(self.client.get(self.q).json()["job"]["can_resume"])
        self.client.post(
            self.q + "/runs", json={**body, "request_key": key(), "resume_id": lease.id}
        ).raise_for_status()
        resumed = jobs.claim(self.factory)
        checkpoint = agent.inputs(resumed).checkpoint
        self.assertEqual(checkpoint["resumed_from"], lease.id)
        self.assertEqual(
            checkpoint["resume_image"], {"image": "fixture", "seal": "immutable"}
        )
        self.assertNotIn("image", checkpoint)
        self.assertFalse(checkpoint["auto_repair"])
        self.assertEqual(checkpoint["cycle"], 0)
        resumed.fail("DISAGREEMENT", "需修订", repair=True)
        self.assertIsNone(jobs.claim(self.factory))

    def test_explicit_pause_changes_request_and_fences_old_attempt(self):
        initial = self.confirm_plan()
        old = agent.inputs(initial).data
        self.client.post(
            self.q + "/runs/" + initial.id + "/cancel", json={}
        ).raise_for_status()
        self.assertTrue(self.client.get(self.q).json()["job"]["can_resume"])
        changed = dict(
            action="draft",
            revision=3,
            request_key=key(),
            confirm=True,
            decision_id=old["proposal"]["id"],
            message="第五问改为负数，逐问实测",
            auto_repair=True,
        )
        self.client.post(self.q + "/runs", json=changed).raise_for_status()
        new = jobs.claim(self.factory)
        self.assertEqual(agent.inputs(new).data["decision"]["text"], changed["message"])
        self.assertTrue(agent.inputs(new).data["decision"]["require_checks"])
        with self.assertRaises(jobs.Stale):
            initial.save(test=True)
        new.fail("MODEL_UNAVAILABLE")
        self.assertEqual(
            self.client.post(
                self.q + "/runs",
                json=dict(
                    action="draft", revision=4, request_key=key(), resume_id=initial.id
                ),
            ).status_code,
            409,
        )
        body = dict(action="draft", revision=4, request_key=key(), resume_id=new.id)
        self.client.post(self.q + "/runs", json=body).raise_for_status()
        self.assertEqual(jobs.claim(self.factory).revision, 4)

    def test_new_plan_clears_the_previous_amendment_without_losing_its_context(self):
        self.create()
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            data = records.get_snapshot(db, draft)
            data.update(
                proposal={"title": "尝试", "outline": list("甲乙丙丁戊")},
                adjustment={"outline": list("新乙丙丁戊")},
                amendment_outline=list("甲乙丙丁戊"),
                adjustment_receipt={"session_hash": "old"},
            )
            records.save_revision(
                db, draft, data, "blocked", "decision", write_key=key()
            )
        self.client.post(
            self.q + "/runs",
            json=dict(
                action="plan", revision=2, request_key=key(), message="换个考点再讨论"
            ),
        ).raise_for_status()
        data = agent.inputs(jobs.claim(self.factory)).data
        self.assertEqual(prompts.active_plan(data)["outline"], list("新乙丙丁戊"))
        for name in ("adjustment", "amendment_outline", "adjustment_receipt"):
            self.assertNotIn(name, data)
        data["proposal"] = {"outline": list("春夏秋冬季")}
        self.assertEqual(prompts.active_plan(data)["outline"], list("春夏秋冬季"))

    def test_resume_rechecks_only_completed_matching_preliminary_evidence(self):
        initial = self.confirm_plan()
        data = agent.inputs(initial).data
        brief = prompts.review_prompt(data, "preliminary")
        review = dict(
            verdict="通过",
            conclusion="已核实",
            issues=[],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        tools = [
            ["skill", opencode.NAME],
            ["read", "source.json"],
            ["read", "repository/src/math.py"],
        ]
        tools.extend(
            ["read", f".agents/skills/{opencode.NAME}/{p}"]
            for p in agent.KIT_FILES[1:4]
        )
        trace = dict(
            request=digest(brief),
            result=json.dumps(review, ensure_ascii=False),
            scope="scope",
            session="old",
            tools=tools,
        )
        initial.save(turns=dict(preliminary=trace, draft={"session": "unfinished"}))
        initial.fail("MODEL_UNAVAILABLE")

        def resume(previous):
            self.client.post(
                self.q + "/runs",
                json=dict(
                    action="draft", revision=3, resume_id=previous.id, request_key=key()
                ),
            ).raise_for_status()
            return jobs.claim(self.factory)

        retry = resume(initial)
        retry.save(turns=dict(preliminary={"session": "interrupted"}))
        retry.fail("MODEL_QUOTA")
        self.assertEqual(self.client.get(self.q).json()["job"]["status"], "paused")
        current = resume(retry)
        writer = agent.Agent(current, Mock(), agent.inputs(current))
        with patch.object(
            writer, "turn", side_effect=AssertionError("new request")
        ) as turn:
            result, receipt = writer.ask(
                "preliminary",
                "preliminary",
                brief,
                lambda v: prompts.review(
                    v, data["kind"], data["proposal"]["sources"], "preliminary"
                ),
                lambda v: {"src/math.py"},
            )
            self.assertEqual(result["verdict"], "通过")
            self.assertEqual(receipt["session_hash"], digest(["scope", "old"]))
            self.assertFalse(writer.sessions)
            turn.assert_not_called()
            with self.assertRaisesRegex(AssertionError, "new request"):
                writer.ask("preliminary", "preliminary", brief + "修改", lambda v: v)
            writer.inputs.checkpoint["prior_preliminary"]["tools"] = []
            with self.assertRaisesRegex(AssertionError, "new request"):
                writer.ask("preliminary", "preliminary", brief, lambda v: v)
        current.fail("BUDGET")

    def test_explicit_per_question_checks_cannot_be_omitted(self):
        self.compose_initial(self.confirm_plan())
        lease = jobs.claim(self.factory)
        lease.fail("PROPOSAL_FORMAT", "格式错误")
        data = self.client.get(self.q).json()["content"]
        action = dict(
            action="draft",
            revision=4,
            request_key=key(),
            message="逐问核对",
            confirm=True,
            decision_id=data["proposal"]["id"],
            auto_repair=True,
            require_checks=True,
        )
        self.assertEqual(
            self.client.post(
                self.q + "/runs", json={**action, "question": 1}
            ).status_code,
            422,
        )
        self.client.post(self.q + "/runs", json=action).raise_for_status()
        new = jobs.claim(self.factory)
        material = agent.inputs(new)
        self.assertTrue(material.data["decision"]["require_checks"])
        brief = prompts.review_prompt(material.data, "preliminary")
        self.assertIn('"topics"', brief)
        self.assertNotIn('"existing_draft"', brief)
        self.assertIn('"previous"', prompts.draft_prompt(material.data, None))
        self.assertIsNone(material.checkpoint["feedback_for_revision"])
        doc = Draft.model_validate(material.data["document"])
        with self.assertRaisesRegex(ValueError, "第 1、3、4、5 问"):
            prompts.require_coverage(material.data, doc)
        prompts.require_coverage(data, doc)
        new.fail("BUDGET")

    def test_coverage_confirmation_does_not_trigger_a_generative_rewrite(self):
        self.create()
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            data = records.get_snapshot(db, draft)
            data["proposal"] = prompts.plan(
                data,
                FILES,
                dict(
                    title="起点",
                    kind=draft.kind,
                    summary="按项核实",
                    suggestion="验证调用",
                    audience="新同事",
                    difficulty="普通",
                    outline=list("甲乙丙丁戊"),
                    static={"2": "原为静态分析"},
                    sources=dict(src=dict(path="src/math.py", start=1, end=2)),
                ),
                online=True,
            )
            records.save_revision(db, draft, data, "waiting", "plan", write_key=key())
        body = dict(
            action="draft",
            revision=2,
            confirm=True,
            decision_id=data["proposal"]["id"],
            request_key=key(),
            auto_repair=True,
            require_checks=True,
        )
        self.client.post(self.q + "/runs", json=body).raise_for_status()
        lease = jobs.claim(self.factory)
        latest = agent.inputs(lease).data
        self.assertNotIn("amend", latest["decision"])
        self.assertEqual(latest["decision"]["check_questions"], [1, 2, 3, 4, 5])
        self.assertEqual(sorted(prompts.required_checks(latest)), [1, 2, 3, 4, 5])
        self.assertEqual(prompts.requirements(latest), [])
        self.assertEqual(latest["proposal"], data["proposal"])
        lease.fail("BUDGET")

    def test_initial_decision_required_stops_chain(self):
        lease = self.confirm_plan()
        self.assertEqual(self.compose_initial(lease, "需考官决定"), 1)
        self.assertIsNone(jobs.claim(self.factory))
        detail = self.client.get(self.q).json()
        self.assertEqual(detail["draft_count"], 0)
        self.assertEqual(detail["stage"], "blocked")

    def test_first_flow_corrects_measured_error_and_revalidates_without_new_decision(
        self,
    ):
        self.compose_initial(self.confirm_plan())
        check = jobs.claim(self.factory)
        # Exercise the same evidence gate using a deterministic simulated run.
        case = agent.inputs(check).data["document"]["questions"][1]["checks"][0]
        observation = dict(
            key=case["key"], plan=digest(case), matches=False, actual=[{"value": 2}]
        )
        check.save(
            observations=dict(status="completed", checks=[observation]),
            predictions={case["key"]: [{"value": 2}]},
        )
        check.fail("DISAGREEMENT", "实测错误", repair=True)
        child = jobs.claim(self.factory)
        self.assertIsNotNone(child)
        material = agent.inputs(child)
        self.assertEqual((child.action, material.checkpoint["question"]), ("draft", 2))
        self.assertEqual(
            material.checkpoint["feedback_for_revision"]["observed"][case["key"]],
            [{"value": 2}],
        )
        doc = material.data["document"]
        corrected = doc["questions"][1]["checks"][0]
        corrected["expected"] = [{"value": 2}]
        writer = agent.Agent(child, Mock(), agent.inputs(child))
        review = dict(
            verdict="通过",
            conclusion="核对完毕",
            issues=[],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        with patch.object(
            writer,
            "ask",
            side_effect=[
                (review, {"session_hash": "pre"}),
                ((doc, {}), {"session_hash": "author"}),
            ],
        ):
            worker.compose(writer)
        recheck = jobs.claim(self.factory)
        self.assertEqual(agent.inputs(recheck).checkpoint["cycle"], 2)
        self.complete_check(recheck, corrected, "通过", [])
        current = self.client.get(self.q).json()
        self.assertEqual((current["stage"], current["draft_count"]), ("review", 2))
        self.assertEqual(sum(h["reason"] == "decision" for h in current["history"]), 1)
        self.assertIsNone(jobs.claim(self.factory))

    def test_unresolved_preliminary_facts_stop_for_a_decision(self):
        first = self.confirm_plan()
        writer = agent.Agent(first, Mock(), agent.inputs(first))
        review = dict(
            verdict="需核实",
            conclusion="缺少事实",
            issues=["核实范围"],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        with patch.object(
            writer,
            "ask",
            side_effect=[
                (review, {"session_hash": "pre"}),
                ({**review, "verdict": "需考官决定"}, {"session_hash": "second"}),
            ],
        ) as ask:
            worker.compose(writer)
        self.assertIn("open_questions", ask.call_args.args[2])
        self.assertEqual(
            self.client.get(self.q).json()["content"]["advice"]["verdict"], "需考官决定"
        )
        self.assertIsNone(jobs.claim(self.factory))

    def test_legacy_first_confirmation_still_only_drafts(self):
        self.compose_initial(self.confirm_plan(False))
        self.assertIsNone(jobs.claim(self.factory))

    def test_exhausted_format_repairs_do_not_restart_the_content_cycle(self):
        lease = self.confirm_plan()
        lease.fail("PROPOSAL_FORMAT", "引用行数超出范围", repair=True)
        self.assertIsNone(jobs.claim(self.factory))
        detail = self.client.get(self.q).json()
        self.assertEqual((detail["revision"], detail["draft_count"]), (3, 0))
        self.assertTrue(detail["job"]["can_resume"])

    def measured_failure(self):
        self.create()
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            data = records.get_snapshot(db, draft)
            proposal = prompts.plan(
                data,
                FILES,
                dict(
                    title="计算",
                    kind=draft.kind,
                    summary="核实数值",
                    suggestion="逐项检查",
                    question="确定吗",
                    sources=dict(src=dict(path="src/math.py", start=1, end=2)),
                ),
            )
            doc = example()
            doc["sources"] = proposal["sources"]
            for i, question in enumerate(doc["questions"]):
                question["sample"] = f"增加到 {i+1}"
            doc["questions"][1]["checks"] = [
                dict(
                    key="wrong",
                    name="检查返回值",
                    steps=[dict(target="src.math.increment", args=[1])],
                    expected=[{"value": 9}],
                )
            ]
            data.update(
                document=Draft.model_validate(doc).model_dump(mode="json"),
                decision={"id": proposal["id"]},
                proposal=proposal,
                plan_receipt={"session_hash": "original-plan"},
            )
            draft.session = {"session": "old-context"}
            records.save_revision(db, draft, data, "draft", "draft", write_key=key())
        self.assertEqual(
            self.client.post(
                self.q + "/validate",
                json=dict(
                    request_key=key(), revision=2, action="validate", auto_repair=True
                ),
            ).status_code,
            422,
        )
        self.client.post(
            self.q + "/validate",
            json=dict(
                request_key=key(),
                revision=2,
                action="validate",
            ),
        ).raise_for_status()
        lease = jobs.claim(self.factory)
        case = data["document"]["questions"][1]["checks"][0]
        report = dict(
            status="completed",
            checks=[
                dict(
                    key="wrong", plan=digest(case), actual=[{"value": 2}], matches=False
                )
            ],
        )
        blind = Mock(lease=lease)
        blind.ask.return_value = (
            dict(wrong=dict(outputs=[{"value": 8}], citation={}, basis="独立预判")),
            {},
        )
        compiled = Mock(draft=Draft.model_validate(data["document"]))
        with (
            patch.object(validation.verification, "observations", return_value=report),
            self.assertRaises(jobs.Rejected) as rejected,
        ):
            validation.verify_behavior(blind, compiled, FILES)
        self.assertEqual(rejected.exception.code, "DISAGREEMENT")
        self.assertIn("预期 9，实测 2", rejected.exception.feedback)
        blind.ask.assert_not_called()
        self.assertNotIn("独立推演", rejected.exception.feedback)
        # Jobs saved before structured feedback only have this human-readable note.
        lease.fail("DISAGREEMENT", "旧版非结构化描述", repair=True)
        self.assertIsNone(jobs.claim(self.factory))
        return data, case

    def test_failed_validation_follows_only_the_same_draft_across_failed_repairs(self):
        data, case = self.measured_failure()
        proposal = data["proposal"]
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertTrue(detail["validation_issues"][0]["revise"])
        self.assertEqual(
            set(detail["validation_issues"][0]), {"question", "message", "revise"}
        )
        self.assertIn("第 2 问", detail["feedback"])
        self.assertNotIn("validation_issues", self.peer.get(self.q).text)
        self.assertNotIn("validation_issues", str(detail["preview"]))

        def revise(revision):
            self.client.post(
                self.q + "/decisions/" + proposal["id"] + "/answer",
                json=dict(
                    request_key=key(),
                    revision=revision,
                    action="draft",
                    question=2,
                    confirm=True,
                    message="按实测修正",
                    decision_id=proposal["id"],
                ),
            ).raise_for_status()
            return jobs.claim(self.factory)

        first = revise(2)
        self.assertFalse(agent.inputs(first).session)
        first.fail("MODEL_UNAVAILABLE")
        failed = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(failed["validation_issues"], detail["validation_issues"])
        self.assertEqual(failed["job"]["error_code"], "MODEL_UNAVAILABLE")
        retry = revise(3)
        material = agent.inputs(retry)
        self.assertEqual(material.checkpoint["revision_issues"][0]["question"], 2)
        for invalid in [dict(use_observed=True), dict(use_observed=True, checks=[])]:
            with self.assertRaises(ValueError):
                prompts.material(
                    data, FILES, {}, 2, invalid, observed={"wrong": [{"value": 2}]}
                )
        with self.assertRaises(ValueError):
            prompts.material(data, FILES, {}, 2, dict(use_observed=True))
        answers = [
            dict(
                verdict="通过",
                conclusion="可以修订",
                issues=[],
                fields=["C1", "C2", "C4"],
                refs=["src"],
            ),
            dict(reference="仅改变说明"),
            dict(
                use_observed=True,
                reference="输入一得到二。",
                sample="参数为一，函数加一并返回二。",
                marks=data["document"]["questions"][1]["marks"],
            ),
        ]
        tools = [
            ("skill", agent.opencode.NAME),
            ("read", "source.json"),
            ("read", "repository/src/math.py"),
        ]
        tools += [
            ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
            for p in agent.KIT_FILES[1:4]
        ]

        def turn(step, role, prompt, *, inline=False):
            if step == "draft":
                self.assertIn("预期 9，实测 2", prompt)
                self.assertIn("use_observed:true", prompt)
                self.assertNotIn("旧版非结构化描述", prompt)
            if step == "draft_repair":
                self.assertIn("仍与实测不符", prompt)
            return dict(
                result=json.dumps(answers.pop(0)),
                scope="test",
                session=role,
                tools=tools,
            )

        instance = agent.Agent(retry, None, material)
        with patch.object(instance, "turn", side_effect=turn):
            worker.compose(instance)
        self.assertFalse(answers)
        latest = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(latest["stage"], "draft")
        self.assertNotIn("proof", latest)
        self.assertNotIn("validation_issues", latest)
        questions = latest["content"]["document"]["questions"]
        self.assertEqual(questions[1]["checks"][0]["expected"], [{"value": 2}])
        self.assertEqual(questions[1]["checks"][0]["steps"], case["steps"])
        self.assertEqual(
            data["document"]["questions"][1]["checks"][0]["expected"], [{"value": 9}]
        )
        self.assertEqual(questions[2:], data["document"]["questions"][2:])
        self.assertEqual(questions[0], data["document"]["questions"][0])
        self.assertIsNone(jobs.claim(self.factory))

    def start_repairs(self, *, question=2):
        data, case = self.measured_failure()
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(detail["repair_limit"], 3)
        decision = data["proposal"]["id"]
        path = self.q + "/decisions/" + decision + "/answer"
        body = dict(
            request_key=key(),
            revision=2,
            action="draft",
            decision_id=decision,
            confirm=True,
            auto_repair=True,
            question=question,
            message="补充等价解释，保持输入不变",
        )
        first = self.client.post(path, json=body).raise_for_status().json()
        self.assertEqual(
            first["id"],
            self.client.post(path, json=body).raise_for_status().json()["id"],
        )
        self.assertEqual(
            self.client.post(path, json={**body, "auto_repair": False}).status_code, 409
        )
        self.assertEqual(first["repair_cycle"], 1)
        lease = jobs.claim(self.factory)
        material = agent.inputs(lease)
        self.assertEqual(material.data["decision"]["text"], body["message"])
        self.assertFalse(material.session)
        draft = agent.Agent(lease, None, material)
        review = dict(
            verdict="通过",
            conclusion="范围清晰",
            issues=[],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        doc = Draft.model_validate(data["document"]).model_dump(mode="json")
        doc["questions"][1]["checks"][0]["expected"] = [{"value": 2}]
        with patch.object(
            draft,
            "ask",
            side_effect=[
                (review, {"session_hash": "pre"}),
                ((doc, {}), {"session_hash": "draft"}),
            ],
        ):
            worker.compose(draft)
        check = jobs.claim(self.factory)
        self.assertEqual((check.action, check.revision), ("validate", 4))
        self.assertEqual(agent.inputs(check).checkpoint["cycle"], 1)
        return first, check, doc["questions"][1]["checks"][0]

    def complete_check(
        self, lease, case, verdict, issues, *, conflict=None, objections=()
    ):
        image = "sha256:" + "b" * 64
        cfg = Mock(audit_model="deepseek-v4-pro", base="sha256:" + "b" * 64)
        cfg.sandbox.images.get.return_value.id = image
        reviewer = agent.Agent(lease, cfg, agent.inputs(lease))
        result = dict(wrong=dict(outputs=case["expected"], citation={}, basis="加一"))
        review = dict(
            verdict=verdict,
            conclusion="独立验证",
            issues=issues,
            refs=["src"],
            fields=list(reviewer.inputs.data["document"]["fields"]),
        )
        report = dict(
            status="completed",
            checks=[
                dict(
                    key=case["key"],
                    actual=case["expected"],
                    matches=True,
                    plan=digest(case),
                )
            ],
        )

        def ask(step, role, prompt, validate, references):
            self.assertEqual(step, role)
            receipt = {"session_hash": role}

            def sealed(result):
                tools = [
                    ("skill", opencode.NAME),
                    ("read", "source.json"),
                    ("read", "repository/src/math.py"),
                    *[
                        ("read", ".agents/skills/" + opencode.NAME + "/" + p)
                        for p in agent.KIT_FILES[1:4]
                    ],
                ]
                parsed = validate(result)
                agent.require_tools(tools, references(parsed))
                receipt.update(
                    input_hash=digest(prompt),
                    output_hash=digest(parsed),
                    model=reviewer.model_for(role),
                    tools=tools,
                )
                return parsed, receipt

            if step == "solve":
                for term in (
                    "评分依据",
                    "增加到",
                    "wrong",
                    "measured",
                    "expected",
                    "anchor",
                    "src.math.increment",
                ):
                    self.assertNotIn(term, prompt)
                return sealed(
                    {
                        f"q{i}": dict(
                            answer=f"返回 {i}。",
                            evidence=dict(path="src/math.py", line=2),
                        )
                        for i in range(1, 6)
                    }
                )
            if agent.audit_role(step):
                packet = json.loads(prompt.splitlines()[-3])
                form = json.loads(prompt.splitlines()[-1])
                self.assertEqual(set(packet["questions"]), set(form) - {"probe"})
                reply = {}
                for k, q in packet["questions"].items():
                    items = [*q["reference"], *q["sample"], *q["observations"]]
                    reply[k] = dict(
                        verdict="一致",
                        basis="源码调用与返回的数值均一致",
                        marks={
                            m: dict(items=items, basis="返回值为输入值加一")
                            for m in q["marks"]
                        },
                    )
                    if "demand" in form[k]:
                        reply[k].update(
                            demand=q["body"],
                            alignment="需从给定输入和源码加一操作推演实际返回值，题面未给出结果",
                        )
                if set(reply).intersection(objections):
                    for name in set(reply).intersection(objections):
                        reply[name] = dict(
                            verdict="需修订",
                            basis="评分依据遗漏了实际处理过程",
                            issues={
                                "m1": "未引用函数中计算新值的关键语句，应核对第二行。"
                            },
                        )
                    return sealed(reply)
                if not facts.wants_probe(packet):
                    return sealed(reply)
                reply["probe"] = dict(
                    question="q2",
                    mark="m1",
                    sample="s1",
                    before=packet["questions"]["q2"]["sample"]["s1"]["text"],
                    equivalent="原值加一得二",
                    mistake="原值乘以二得二",
                    basis="区分加一与乘二的规则",
                )
                return sealed(reply)
            if step == "blind":
                self.assertNotIn("检查返回值", prompt)
                self.assertNotIn("wrong", prompt)
                self.assertNotIn("measured", prompt)
                if conflict:
                    result["wrong"]["outputs"] = [{"value": 8}]
                return result, receipt
            if step == "reconcile":
                self.assertNotIn("wrong", prompt)
                self.assertIn('"prediction":[{"value":8}]', prompt)
                self.assertIn('"measured":[{"value":2}]', prompt)
                entry = dict(
                    verdict="已解释",
                    basis="初次推演未按实际参数一执行加一操作",
                    evidence=dict(path="src/math.py", start=1, end=2),
                    outputs=case["expected"],
                )
                # Exercise the real bounded correction loop. A contradictory
                # reader repeats its claim and delivery must still be blocked.
                reply = dict(
                    scope="test",
                    session=role,
                    tools=[
                        ("skill", agent.opencode.NAME),
                        ("read", "source.json"),
                        ("read", "repository/src/math.py"),
                        *[
                            ("read", ".agents/skills/" + agent.opencode.NAME + "/" + p)
                            for p in agent.KIT_FILES[1:4]
                        ],
                    ],
                    result=json.dumps({"case1": {**entry, **conflict}}),
                )
                with patch.object(reviewer, "turn", return_value=reply) as turn:
                    parsed, receipt = agent.Agent.ask(
                        reviewer, step, role, prompt, validate, references
                    )
                self.assertEqual(turn.call_count, 2 if "outputs" in conflict else 1)
                self.assertEqual(references(parsed), {"src/math.py"})
                return parsed, receipt
            self.assertEqual(step, "final")
            if verdict == "需考官决定":
                review["choice"] = dict(
                    reason="关键取舍",
                    quote=reviewer.inputs.data["goal"],
                    consequence="两种范围会改变考查内容，需选择。",
                )
            if verdict == "通过":
                options = json.loads(prompt.splitlines()[-1])["evidence"]["pair"][
                    "options"
                ]
                review["contrast"] = dict(
                    equivalent=next(
                        k for k, v in options.items() if v == "原值加一得二"
                    ),
                    basis="源码只做加法",
                )
            if conflict:
                self.assertIn("初次推演未按实际参数", prompt)
                self.assertIn('"measured":[{"value":2}]', prompt)
                self.assertNotIn('"predictions"', prompt)
                self.assertNotIn('{"value":8}', prompt)
            return sealed(review)

        with (
            patch.object(validation.images, "create_image", return_value=image),
            patch.object(validation.execution, "collect", return_value={}),
            patch.object(
                validation.verification, "observations", return_value=report
            ) as observe,
            patch.object(reviewer, "ask", side_effect=ask),
        ):
            validation.validate(reviewer)
        self.assertEqual(observe.call_count, 2 if conflict else 1)

    def test_successful_recheck_stops_for_publication_confirmation(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        row = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(row["stage"], "review")
        self.assertTrue(row["proof"]["question_version_id"])
        self.assertEqual(
            set(row["proof"]["assignments"]), {f"q{i}" for i in range(1, 6)}
        )
        item = row["proof"]["assignments"]["q1"]
        self.assertEqual(set(item), {"demand", "alignment"})
        self.assertIn(
            item["demand"], row["content"]["document"]["questions"][0]["body"]
        )
        self.assertNotIn("assignments", row["preview"])
        self.assertEqual(row["revision"], 4)
        self.assertIsNone(jobs.claim(self.factory))

    def test_grouped_audits_must_reverify_exact_coverage_and_distinct_reads(self):
        _, lease, case = self.start_repairs()
        with (
            patch.object(facts, "GROUP_CHARS", 1),
            patch.object(evidence, "verify", wraps=evidence.verify) as verify,
        ):
            self.complete_check(lease, case, "通过", [])
            subject, doc, chain = verify.call_args.args
            for k in ["audit", "audit2", "audit3", "audit4", "audit5"]:
                self.assertEqual(
                    chain["checks"][k]["receipt"]["model"], "deepseek-v4-pro"
                )
            for change in ("missing", "other", "session", "input", "output"):
                bad = deepcopy(chain)
                group = bad["checks"]["audit3"]
                if change == "missing":
                    del bad["checks"]["audit3"]
                elif change == "other":
                    bad["checks"]["audit3"] = bad["checks"]["audit2"]
                elif change == "session":
                    group["receipt"]["session_hash"] = "audit4"
                elif change == "input":
                    group["receipt"]["input_hash"] = "wrong"
                else:
                    group["result"]["q3"]["basis"] = "更改其中一组的审查结论"
                with (
                    self.subTest(change=change),
                    self.assertRaises((jobs.Rejected, RunError)),
                ):
                    evidence.verify(subject, doc, bad)

    def test_pretrial_conflict_retires_old_approval_without_starting_trial(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        row = self.client.get(self.q).raise_for_status().json()
        body = dict(
            request_key=key(),
            action="release",
            revision=row["revision"],
            proof_hash=row["proof"]["hash"],
            confirm=True,
        )
        with patch.object(records, "releases_enabled", return_value=True):
            self.client.post(self.q + "/runs", json=body).raise_for_status()
            lease = jobs.claim(self.factory)
            with (
                patch.object(
                    prompts, "verified_conflicts", return_value={"q1": "旧稿有冲突"}
                ),
                patch.object(trial, "run") as run,
                self.assertRaises(jobs.Rejected) as rejected,
            ):
                worker.process(lease, Mock())
            run.assert_not_called()
            error = rejected.exception
            self.assertEqual(error.code, "MATERIALS")
            self.assertIn("旧稿有冲突", error.feedback)
            lease.fail(error.code, error.feedback, repair=True)
            result = self.client.get(self.q).raise_for_status().json()
            self.assertEqual(result["stage"], "draft")
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["revision"], row["revision"])
            self.assertNotIn("proof", result)
            self.assertIsNone(jobs.claim(self.factory))
            denied = self.client.post(
                self.q + "/runs", json={**body, "request_key": key()}
            )
            self.assertEqual(denied.status_code, 409)

    def test_locked_score_dispute_requires_its_own_decision_without_new_revision(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        row = self.client.get(self.q).raise_for_status().json()
        body = dict(
            action="release",
            revision=row["revision"],
            proof_hash=row["proof"]["hash"],
            confirm=True,
        )

        def post(**extra):
            return self.client.post(
                self.q + "/runs", json={**body, "request_key": key(), **extra}
            )

        with patch.object(records, "releases_enabled", return_value=True):
            self.assertEqual(post(trial_risk_hash="0" * 64).status_code, 409)
            post().raise_for_status()
            publish = jobs.claim(self.factory)
            contrast = dict(
                criterion="q2.result",
                maximum=20,
                probe=row["proof"]["verification"]["contrast"],
            )
            trials = [
                dict(
                    sample=name,
                    answers_hash=name,
                    total=total,
                    scores={"q2.result": points},
                    locked=True,
                    worker_completed=True,
                    rule="rule",
                    receipt=name,
                    submission_id=name,
                    suggestion_hash=name,
                )
                for name, total, points in zip(
                    trial.TEXT_SAMPLES,
                    [100, 20, 0, 100, 100],
                    [20, 0, 0, 20, 20],
                    strict=True,
                )
            ]
            publish.save(trials=trials)
            with self.assertRaises(jobs.Rejected) as exc:
                trial.discriminate(publish, trials, contrast)
            publish.fail(exc.exception.code, exc.exception.feedback, repair=True)
            detail = self.client.get(self.q).raise_for_status().json()
            risk = detail["trial_risk"]
            self.assertEqual(detail["repair_limit"], 0)
            self.assertEqual(detail["proof"]["hash"], body["proof_hash"])
            self.assertEqual(detail["revision"], row["revision"])
            self.assertIsNone(jobs.claim(self.factory))
            for wrong in (
                {},
                {"trial_risk_hash": "0" * 64},
                {"trial_risk_hash": risk["hash"], "proof_hash": "0" * 64},
            ):
                self.assertEqual(post(**wrong).status_code, 409)
            self.assertEqual(
                post(trial_risk_hash=risk["hash"], confirm=False).status_code, 422
            )
            self.assertEqual(
                post(action="discuss", trial_risk_hash=risk["hash"]).status_code, 422
            )
            accepted = dict(trial_risk_hash=risk["hash"], request_key=key())
            first = post(**accepted).raise_for_status().json()
            self.assertEqual(
                post(**accepted).raise_for_status().json()["id"], first["id"]
            )
            release = jobs.claim(self.factory)
            self.assertEqual(
                (release.action, release.revision), ("release", row["revision"])
            )
            self.assertEqual(
                agent.inputs(release).checkpoint["risk_decision"]["hash"], risk["hash"]
            )
            release.fail("INTERRUPTED")
            restored = self.client.get(self.q).raise_for_status().json()
            self.assertEqual(restored["trial_risk"], risk)
            self.assertEqual(restored["proof"]["trials"], trials)
            self.assertEqual(post().status_code, 409)
            post(trial_risk_hash=risk["hash"]).raise_for_status()
            self.assertEqual(jobs.claim(self.factory).revision, row["revision"])

    def test_failed_trial_retains_scores_and_targets_only_the_disputed_criterion(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        row = self.client.get(self.q).raise_for_status().json()
        body = dict(
            request_key=key(),
            action="release",
            revision=row["revision"],
            proof_hash=row["proof"]["hash"],
            confirm=True,
        )
        with patch.object(records, "releases_enabled", return_value=True):
            self.client.post(self.q + "/runs", json=body).raise_for_status()
            publish = jobs.claim(self.factory)
            publish.step("grading", sample="mistake")
            contrast = dict(
                criterion="q2.result",
                maximum=20,
                probe=row["proof"]["verification"]["contrast"],
            )
            trials = [
                dict(
                    sample=name,
                    answers_hash=name,
                    total=total,
                    scores={"q2.result": score},
                )
                for name, total, score in zip(
                    trial.TEXT_SAMPLES,
                    [100, 20, 0, 100, 100],
                    [20, 0, 0, 20, 20],
                    strict=True,
                )
            ]
            with self.assertRaises(jobs.Rejected) as caught:
                trial.discriminate(publish, trials, contrast)
            exc = caught.exception
            self.assertEqual(exc.code, "TRIAL_CONTRAST")
            publish.fail(exc.code, exc.feedback, repair=True)
            failed = self.client.get(self.q).raise_for_status().json()
            self.assertEqual(failed["stage"], "draft")
            self.assertEqual(failed["repair_limit"], 3)
            self.assertNotIn("proof", failed)
            self.assertIn("第 2 问第 1 个评分点", failed["feedback"])
            self.assertIn("关键误解得 20 分", failed["feedback"])
            self.assertIsNone(jobs.claim(self.factory))
            retry = dict(
                action="draft",
                decision_id=row["content"]["proposal"]["id"],
                confirm=True,
                auto_repair=True,
                revision=row["revision"],
                request_key=key(),
            )
            self.assertEqual(
                self.client.post(
                    self.q + "/runs", json={**retry, "question": 3}
                ).status_code,
                422,
            )
            self.client.post(self.q + "/runs", json=retry).raise_for_status()
            next_job = jobs.claim(self.factory)
            checkpoint = agent.inputs(next_job).checkpoint
            self.assertTrue(checkpoint["continue_review"])
            self.assertEqual(checkpoint["limit_question"], 2)
            self.assertEqual(
                checkpoint["feedback_for_revision"]["contrast"]["scores"]["mistake"], 20
            )
            self.assertNotIn("trial_result", checkpoint)
            self.assertIsNone(checkpoint["proof_hash"])

    def discussion(
        self, message, *, action="discuss", result=None, cancel=False, fail=False
    ):
        revision = self.client.get(self.q).json()["revision"]
        body = dict(
            action=action, message=message, revision=revision, request_key=key()
        )
        queued = self.client.post(self.q + "/runs", json=body).raise_for_status().json()
        self.assertEqual(queued["action"], "discuss")
        self.assertEqual(
            self.client.post(self.q + "/runs", json=body).json()["id"], queued["id"]
        )
        lease = jobs.claim(self.factory)
        self.assertEqual(lease.id, queued["id"])
        if cancel:
            self.client.post(
                self.q + "/runs/" + lease.id + "/cancel", json={}
            ).raise_for_status()
            with self.assertRaises(jobs.Stale):
                lease.save(late=True)
        elif fail:
            lease.fail("PROPOSAL_FORMAT", "internal failure")
        else:

            def respond(step, role, prompt, validate, references):
                self.assertEqual(role, "discuss")
                self.assertIn(message, prompt)
                parsed = validate(result or dict(answer="根据输入加一", refs=["src"]))
                self.assertEqual(references(parsed), {"src/math.py"})
                return parsed, dict(session_hash="consult", output_hash=digest(parsed))

            with patch.object(agent.Agent, "ask", side_effect=respond):
                worker.process(lease, Mock())
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(detail["revision"], revision)
        self.assertNotIn("reply_receipt", json.dumps(detail["discussions"]))
        return detail["discussions"][-1]

    def test_narrow_direct_instruction_cannot_silently_change_other_questions(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        before = self.client.get(self.q).json()
        edit = dict(
            action="draft",
            revision=4,
            request_key=key(),
            confirm=True,
            auto_repair=True,
            decision_id=before["content"]["proposal"]["id"],
            message="保留其他题目，只调整第 2 问的评分点，结果 8 分，理由 12 分",
        )
        self.assertEqual(
            self.client.post(
                self.q + "/runs", json={**edit, "question": 3}
            ).status_code,
            422,
        )
        self.assertEqual(self.client.get(self.q).json()["proof"], before["proof"])
        job = self.client.post(self.q + "/runs", json=edit).raise_for_status().json()
        self.assertEqual(job["question"], 2)
        self.assertEqual(
            self.client.post(self.q + "/runs", json=edit).json()["id"], job["id"]
        )
        next_job = jobs.claim(self.factory)
        info = agent.inputs(next_job)
        self.assertEqual(info.checkpoint["limit_question"], 2)
        self.assertTrue(info.data["decision"]["marks_only"])
        next_job.fail("BUDGET")

    def test_consultation_never_replaces_proof_and_revision_acceptance_is_fenced(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [])
        before = self.client.get(self.q).json()
        plain = self.discussion("解释一下第二问如何给分")
        self.assertEqual(plain["reply"]["answer"], "根据输入加一")
        original = before["content"]["document"]["questions"][1]["marks"]
        self.assertEqual(
            plain["rubric"],
            {
                "question": 2,
                "marks": [
                    {"points": m["points"], "anchor": m["anchor"]} for m in original
                ],
            },
        )
        self.assertIsNone(plain["reply"]["question"])
        apply = dict(
            action="draft",
            revision=4,
            confirm=True,
            auto_repair=True,
            request_key=key(),
            decision_id=before["content"]["proposal"]["id"],
            discussion_id=plain["id"],
        )
        self.assertEqual(
            self.client.post(self.q + "/runs", json=apply).status_code, 409
        )
        change = dict(
            answer="可保留其余题目",
            refs=["src"],
            change="只修改第二问的评分点",
            question=2,
        )
        stale = self.discussion("改第二问", result=change)
        fresh = self.discussion("保持其余问题", result=change)
        self.discussion("取消", cancel=True)
        self.discussion("格式故障", fail=True)
        updated = self.client.get(self.q).json()
        for k in (
            "stage",
            "content",
            "job",
            "digest",
            "proof",
            "revision",
            "history",
            "requirements",
        ):
            self.assertEqual(before[k], updated[k], k)
        self.assertEqual(len(updated["discussions"]), 5)
        for bad in [
            dict(discussion_id=stale["id"], question=2),
            dict(discussion_id=fresh["id"], question=1),
            dict(discussion_id=fresh["id"], question=2, message="全题重写"),
        ]:
            self.assertEqual(
                self.client.post(self.q + "/runs", json={**apply, **bad}).status_code,
                409,
            )
        apply.update(discussion_id=fresh["id"], question=2)
        self.client.post(self.q + "/runs", json=apply).raise_for_status()
        now = self.client.get(self.q).json()
        self.assertNotIn("proof", now)
        self.assertFalse(now["discussions"][-1]["current"])
        self.assertEqual(now["discussions"][0]["rubric"], plain["rubric"])
        self.assertEqual(now["requirements"][-1], "保持其余问题")
        self.assertEqual(now["content"]["decision"]["suggestion"], change["change"])
        next_job = jobs.claim(self.factory)
        self.assertEqual(agent.inputs(next_job).checkpoint["limit_question"], 2)
        next_job.fail("BUDGET")

    def test_discussion_after_pause_preserves_resume_and_replanning_needs_new_confirmation(
        self,
    ):
        self.compose_initial(self.confirm_plan())
        lease = jobs.claim(self.factory)
        self.client.post(
            self.q + "/runs/" + lease.id + "/cancel", json={}
        ).raise_for_status()
        self.discussion("查看思路")
        row = self.client.get(self.q).json()
        self.assertTrue(row["job"]["can_resume"])
        self.client.post(
            self.q + "/runs",
            json=dict(
                action="validate", resume_id=lease.id, revision=4, request_key=key()
            ),
        ).raise_for_status()
        jobs.claim(self.factory).fail("BUDGET")
        plan = dict(
            title="重写",
            kind="repository_understanding",
            summary="新方向",
            suggestion="建议",
            audience="新手",
            difficulty="初级",
            outline=list("甲乙丙丁戊"),
            sources=dict(src=dict(path="src/math.py", start=1, end=2)),
        )
        result = self.discussion("换个方向", action="plan", result=plan)
        self.assertEqual(row["content"], self.client.get(self.q).json()["content"])
        apply = dict(
            action="draft",
            revision=4,
            confirm=True,
            auto_repair=True,
            request_key=key(),
            decision_id=row["content"]["proposal"]["id"],
            discussion_id=result["id"],
        )
        self.assertEqual(
            self.client.post(self.q + "/runs", json=apply).status_code, 409
        )
        apply["decision_id"] = result["proposal"]["id"]
        self.client.post(self.q + "/runs", json=apply).raise_for_status()
        lease = jobs.claim(self.factory)
        data = agent.inputs(lease).data
        self.assertEqual(data["decision"]["id"], result["proposal"]["id"])
        self.assertEqual(data["decision"]["check_questions"], [1, 2, 3, 4, 5])
        self.assertNotIn('"previous"', prompts.draft_prompt(data, None))
        lease.fail("BUDGET")

    def test_examiner_decision_stops_even_inside_a_repair_chain(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "需考官决定", ["第 2 问是否改为两次累加？"])
        self.assertIsNone(jobs.claim(self.factory))
        row = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(row["stage"], "blocked")
        self.assertEqual(row["repair_limit"], 0)

    def test_actionable_review_follows_scope_and_retains_review_notes(self):
        _, lease, case = self.start_repairs()
        note = "第 2 问评分点应补充等价解释。"
        self.complete_check(lease, case, "需核实", [note])
        next_job = jobs.claim(self.factory)
        self.assertEqual(next_job.action, "draft")
        checkpoint = agent.inputs(next_job).checkpoint
        self.assertEqual(checkpoint["question"], 2)
        self.assertEqual(checkpoint["feedback_for_revision"]["issues"], [note])

    def test_review_only_interruption_preserves_rejected_parent_but_no_approval(self):
        _, lease, case = self.start_repairs()
        note = "第 2 问评分点应补充等价解释。"
        self.complete_check(lease, case, "需核实", [note])
        child = jobs.claim(self.factory)
        member = agent.Agent(child, None, agent.inputs(child))
        review = dict(
            verdict="需核实",
            conclusion="原方案中有额外示例",
            issues=["核对当前输入数量"],
            refs=["src"],
            fields=["C1", "C2", "C4"],
        )
        with patch.object(
            member,
            "ask",
            side_effect=[
                (review, {"session_hash": "pre2"}),
                (review, {"session_hash": "second2"}),
            ],
        ):
            worker.compose(member)
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(
            (detail["stage"], detail["revision"], detail["repair_limit"]),
            ("blocked", 5, 3),
        )
        self.assertNotIn("proof", detail)
        self.assertEqual(detail["pending_review"], dict(revision=4, issues=[note]))
        self.assertEqual(
            self.client.post(
                self.q + "/runs",
                json=dict(request_key=key(), revision=5, action="validate"),
            ).status_code,
            409,
        )
        with self.factory.begin() as db:
            draft = records.get_draft(db, self.task, "q1")
            last = db.scalar(records.recent_work(self.task, "q1").limit(1))
            before = records.get_snapshot(db, draft)
            self.assertEqual(
                records.pending_review(db, draft, before, last)["issues"], [note]
            )
            before["document"]["questions"][1]["body"] += "修改正文"
            self.assertIsNone(records.pending_review(db, draft, before, last))
            before = records.get_snapshot(db, draft)
            before["advice"]["verdict"] = "需考官决定"
            self.assertIsNone(records.pending_review(db, draft, before, last))
        decision = detail["content"]["proposal"]["id"]
        path = self.q + "/decisions/" + decision + "/answer"
        self.client.post(
            path,
            json=dict(
                request_key=key(),
                revision=5,
                action="draft",
                decision_id=decision,
                confirm=True,
                auto_repair=True,
            ),
        ).raise_for_status()
        resumed = jobs.claim(self.factory)
        material = agent.inputs(resumed)
        self.assertTrue(material.data["decision"]["review_changes"])
        self.assertEqual(material.checkpoint["question"], 2)
        self.assertEqual(material.checkpoint["feedback_for_revision"]["issues"], [note])
        self.assertTrue(material.checkpoint["continue_review"])
        resumed.fail("RUNTIME")

    def test_reconciliation_preserves_prediction_and_still_requires_final_review(self):
        _, lease, case = self.start_repairs()
        self.complete_check(lease, case, "通过", [], conflict={"verdict": "已解释"})
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual((detail["stage"], detail["revision"]), ("review", 4))
        behavior = detail["proof"]["behavior"]
        self.assertEqual(behavior["predictions"]["wrong"], [{"value": 8}])
        self.assertEqual(behavior["repeat"], behavior["results"])
        correction = behavior["reconciliation"]["wrong"]
        self.assertEqual(correction["outputs"], case["expected"])
        self.assertIn("return n+1", correction["citation"]["quote"])
        self.assertNotIn("reconciliation_receipt", behavior)
        self.assertIsNone(jobs.claim(self.factory))

    def test_unresolved_blind_error_cannot_trigger_edit_or_publish(self):
        _, lease, case = self.start_repairs()
        with self.assertRaises(jobs.Rejected) as rejected:
            self.complete_check(lease, case, "通过", [], conflict={"verdict": "存疑"})
        self.assertEqual(rejected.exception.code, "UNRESOLVED_CHECK")
        lease.fail(rejected.exception.code, rejected.exception.feedback, repair=True)
        self.assertIsNone(jobs.claim(self.factory))
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(detail["repair_limit"], 0)
        self.assertNotIn("proof", detail)
        self.assertFalse(detail["job"]["can_resume"])
        self.assertEqual(
            detail["disputed_checks"],
            [
                dict(
                    key=case["key"],
                    predicted=[dict(value=8)],
                    actual=[dict(value=2)],
                    repeated=[dict(value=2)],
                )
            ],
        )

    def test_reconciliation_cannot_confirm_wrong_values(self):
        _, lease, case = self.start_repairs()
        with self.assertRaises(jobs.Rejected) as rejected:
            self.complete_check(
                lease, case, "通过", [], conflict={"outputs": [{"value": 8}]}
            )
        self.assertEqual(rejected.exception.code, "UNRESOLVED_CHECK")
        lease.fail(rejected.exception.code, rejected.exception.feedback, repair=True)
        self.assertIsNone(jobs.claim(self.factory))
        detail = self.client.get(self.q).raise_for_status().json()
        self.assertTrue(detail["job"]["can_resume"])
        self.assertNotIn("proof", detail)
        self.assertEqual(detail["disputed_checks"][0]["actual"], case["expected"])
        self.client.post(
            self.q + "/runs",
            json=dict(
                action="validate",
                revision=detail["revision"],
                resume_id=lease.id,
                request_key=key(),
            ),
        ).raise_for_status()
        resumed = jobs.claim(self.factory)
        checkpoint = agent.inputs(resumed).checkpoint
        self.assertTrue(checkpoint["auto_repair"])
        self.assertNotIn("prior_resolution", checkpoint)
        self.assertEqual(resumed.revision, lease.revision)
        resumed.fail("RUNTIME")

    def test_changed_second_observation_stops_before_model(self):
        _, lease, case = self.start_repairs()
        reader = Mock(lease=lease)
        candidate = Mock(
            draft=Draft.model_validate(agent.inputs(lease).data["document"])
        )
        row = dict(
            key=case["key"], plan=digest(case), matches=True, actual=case["expected"]
        )
        report = dict(status="completed", checks=[row])
        changed = dict(
            status="completed",
            checks=[{**row, "actual": [{"value": 8}], "matches": False}],
        )
        with (
            patch.object(validation.verification, "observations", return_value=changed),
            self.assertRaises(jobs.Rejected) as rejected,
        ):
            validation.reconcile(
                reader, candidate, FILES, [{"key": case["key"]}], {"results": report}
            )
        self.assertEqual(rejected.exception.code, "UNSTABLE_CHECK")
        reader.ask.assert_not_called()

    def test_pause_at_job_boundary_stops_descendant_and_not_next_request(self):
        first, lease, _ = self.start_repairs()
        url = self.q + "/runs/" + first["id"] + "/cancel"
        stopped = self.client.post(url, json={}).raise_for_status().json()
        self.assertEqual(stopped["id"], lease.id)
        self.assertEqual(stopped["status"], "cancelled")
        with self.assertRaises(jobs.Stale):
            lease.fail("DISAGREEMENT", repair=True)
        self.client.post(
            self.q + "/validate",
            json=dict(request_key=key(), revision=4, action="validate"),
        ).raise_for_status()
        self.client.post(url, json={}).raise_for_status()
        later = jobs.claim(self.factory)
        self.assertNotEqual(later.id, lease.id)
        later.fail("CONTROLS", "新请求没有自动授权", repair=True)
        self.assertIsNone(jobs.claim(self.factory))

    def test_scoped_repair_may_not_expand(self):
        _, lease, _ = self.start_repairs()
        lease.fail("MATERIALS", "整题有误", repair=True)
        self.assertIsNone(jobs.claim(self.factory))

    def test_only_explicit_confirmation_can_extend_repair_to_reviewed_questions(self):
        _, lease, case = self.start_repairs(question=2)
        self.complete_check(lease, case, "需核实", [], objections=("q1", "q3"))
        self.assertIsNone(jobs.claim(self.factory))
        view = self.client.get(self.q).raise_for_status().json()
        self.assertEqual(view["review_scope"], [1, 3])
        body = dict(
            action="draft",
            confirm=True,
            auto_repair=True,
            revision=view["revision"],
            decision_id=view["content"]["proposal"]["id"],
            proof_hash=view["proof"]["hash"],
            request_key=key(),
            review_scope=[1, 3],
        )
        for override in (
            dict(review_scope=None),
            dict(review_scope=[1]),
            dict(review_scope=[1, 2, 3]),
            dict(proof_hash="0" * 64),
            dict(question=1),
            dict(message="顺便改动别的问题"),
            dict(confirm=False),
            dict(action="validate"),
            dict(auto_repair=False),
        ):
            with self.subTest(override=override):
                result = self.client.post(self.q + "/runs", json={**body, **override})
                self.assertIn(result.status_code, (409, 422))
        scheduled = (
            self.client.post(self.q + "/runs", json=body).raise_for_status().json()
        )
        self.assertEqual(
            self.client.post(self.q + "/runs", json=body).json()["id"], scheduled["id"]
        )
        member = jobs.claim(self.factory)
        material = agent.inputs(member)
        data = material.data
        self.assertTrue(material.checkpoint["continue_review"])
        self.assertEqual(data["decision"]["review_scope"], [1, 3])
        self.assertEqual(data["decision"]["review_proof"], view["proof"]["hash"])
        self.assertNotIn("question", data["decision"])
        doc = Draft.model_validate(data["document"])
        doc.questions[0].sample = "补充第一题的说明"
        prompts.finish(data, material.files, doc, data["variants"])
        doc.questions[1].sample = "偷偷改动第二题"
        with self.assertRaisesRegex(ValueError, "只能修订"):
            prompts.finish(data, material.files, doc, data["variants"])
        member.fail("BUDGET")

    def test_auto_repair_stops_at_budget(self):
        _, lease, _ = self.start_repairs(question=None)
        for cycle in range(1, records.MAX_REPAIRS + 1):
            self.assertEqual(agent.inputs(lease).checkpoint["cycle"], cycle)
            lease.fail("MATERIALS", "材料缺口", repair=True)
            lease = jobs.claim(self.factory)
            if cycle == records.MAX_REPAIRS:
                self.assertIsNone(lease)
                break
            self.assertEqual(lease.action, "draft")
            with lease.transaction() as (db, job, draft):
                lease.complete(db, job)
                records.follow_up(db, draft, job, "validate")
            lease = jobs.claim(self.factory)

    def test_measured_disagreement_enqueues_fresh_targeted_draft(self):
        _, lease, case = self.start_repairs()
        lease.save(
            observations=dict(
                status="completed",
                checks=[
                    dict(
                        key=case["key"],
                        plan=digest(case),
                        matches=False,
                        actual=[{"value": 3}],
                    )
                ],
            ),
            predictions={case["key"]: [{"value": 2}]},
        )
        lease.fail("DISAGREEMENT", "实测变更", repair=True)
        next_job = jobs.claim(self.factory)
        material = agent.inputs(next_job)
        self.assertEqual((next_job.action, next_job.revision), ("draft", 4))
        self.assertEqual(material.checkpoint["question"], 2)
        self.assertEqual(material.checkpoint["cycle"], 2)
        self.assertEqual(
            material.checkpoint["feedback_for_revision"]["observed"][case["key"]],
            [{"value": 3}],
        )
        next_job.fail("MODEL_UNAVAILABLE", repair=True)
        self.assertIsNone(jobs.claim(self.factory))

    def test_parallel_mismatches_remain_one_scoped_revision_across_resume(self):
        self.compose_initial(self.confirm_plan())
        first = jobs.claim(self.factory)
        with first.transaction() as (db, job, draft):
            data = records.get_snapshot(db, draft)
            q = data["document"]["questions"]
            second = q[1]["checks"][0]
            other = {
                **second,
                "key": "also_wrong",
                "steps": [{**second["steps"][0], "args": [5]}],
            }
            q[3]["checks"] = [other]
            first.complete(db, job)
            records.save_revision(db, draft, data, "draft", "draft", write_key=key())
            records.follow_up(db, draft, job, "validate")
        check = jobs.claim(self.factory)
        report = dict(
            status="completed",
            checks=[
                dict(
                    key=c["key"], plan=digest(c), actual=[dict(value=v)], matches=False
                )
                for c, v in [(second, 2), (other, 6)]
            ],
        )
        check.save(observations=report, repeat=report, before_blind=True)
        check.fail("DISAGREEMENT", "两问有冲突", repair=True)
        child = jobs.claim(self.factory)
        self.assertEqual(agent.inputs(child).checkpoint["questions"], [2, 4])
        child.fail("TIMEOUT")
        self.client.post(
            self.q + "/runs",
            json=dict(
                action="draft",
                request_key=key(),
                revision=child.revision,
                resume_id=child.id,
            ),
        ).raise_for_status()
        resumed = jobs.claim(self.factory)
        checkpoint = agent.inputs(resumed).checkpoint
        self.assertEqual(checkpoint["questions"], [2, 4])
        self.assertEqual(
            checkpoint["feedback_for_revision"]["observed"],
            {"wrong": [{"value": 2}], "also_wrong": [{"value": 6}]},
        )
        self.assertEqual(checkpoint["cycle"], 2)
        resumed.fail("BUDGET")

    def test_multiple_mismatches_never_expand_single_question_consent(self):
        _, lease, _ = self.start_repairs()
        with patch.object(
            records,
            "validation_issues",
            return_value=[{"question": i, "revise": True} for i in [2, 4]],
        ):
            lease.fail("DISAGREEMENT", "修订超出授权", repair=True)
        self.assertIsNone(jobs.claim(self.factory))

    def test_expiry_cancellation_quota_and_sealed_identity(self):
        job = self.enqueue()
        lease = jobs.claim(self.factory, jobs.Budget(1, 500, 20))
        self.assertEqual(job["id"], lease.id)
        self.assertEqual(
            self.client.patch(
                self.q, json=dict(request_key=key(), revision=1, goal="x")
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                self.q + "/runs",
                json=dict(request_key=key(), revision=1, action="plan"),
            ).status_code,
            409,
        )
        lease.reserve(100, 20, model="deepseek-v4-pro")
        with self.assertRaisesRegex(RunError, "BUDGET"):
            lease.reserve(1, 1)
        self.assertEqual(
            self.client.get(self.t + "/studio").json()["usage"]["uncertain"], 1
        )
        lease.meter(
            {"prompt_tokens": 15, "completion_tokens": 6, "prompt_cache_hit_tokens": 7}
        )
        with self.assertRaises(RunError):
            lease.meter({"prompt_tokens": 10, "completion_tokens": 5})
        lease.save(foo="private_session")
        self.assertNotIn("private_session", self.client.get(self.q).text)
        with self.factory.begin() as db:
            db.get(AuthoringRun, lease.id).deadline = int(time.time()) - 1
        recovered = jobs.claim(self.factory)
        self.assertNotEqual(lease.token, recovered.token)
        self.assertEqual(recovered.id, lease.id)
        with self.assertRaises(jobs.Stale):
            lease.step("late")
        with recovered.transaction() as (_, row, _draft):
            self.assertEqual(row.checkpoint["foo"], "private_session")
        url = self.q + "/runs/" + lease.id + "/cancel"
        self.assertEqual(self.peer.post(url).status_code, 404)
        self.assertEqual(self.client.post(url).json()["status"], "cancelled")
        with self.assertRaises(jobs.Stale):
            recovered.save(after=True)
        self.assertEqual(
            self.client.get(self.t + "/studio").json()["usage"],
            dict(requests=1, uncertain=0, input=15, output=6, cached=7),
        )
        self.assertEqual(
            self.client.get(self.t + "/studio").json()["model_usage"],
            [
                dict(
                    name="DeepSeek Pro",
                    requests=1,
                    uncertain=0,
                    input=15,
                    output=6,
                    cached=7,
                )
            ],
        )

    def test_concurrent_authors_and_idempotency(self):
        self.create()
        body = dict(request_key=key(), revision=1, action="plan")

        def start(_):
            return (
                self.client.post(self.q + "/runs", json=body)
                .raise_for_status()
                .json()["id"]
            )

        with ThreadPoolExecutor(max_workers=3) as pool:
            ids = list(pool.map(start, range(3)))
        self.assertEqual(len(set(ids)), 1)
        same_owner = self.new_task(self.client)
        for client, task in ((self.client, same_owner), (self.peer, self.other)):
            client.post(
                task + "/drafts", json=self.form(self.upload(client, task))
            ).raise_for_status()
            client.post(task + "/drafts/q1/runs", json=body).raise_for_status()
        first = jobs.claim(self.factory)
        second = jobs.claim(self.factory)
        self.assertEqual(
            {first.owner, second.owner}, {self.owner, self.owner + "_peer"}
        )
        self.assertIsNone(jobs.claim(self.factory))
        first.fail("MODEL_LIMIT")
        second.fail("BUDGET")
        self.assertIsNotNone(jobs.claim(self.factory))

    def test_no_confirmation_without_review_or_different_db(self):
        self.create()
        for action in ("draft", "validate", "release"):
            row = self.client.post(
                self.q + "/runs",
                json=dict(
                    request_key=key(),
                    revision=1,
                    action=action,
                    confirm=True,
                    decision_id="f" * 64,
                    proof_hash="e" * 64,
                ),
            )
            self.assertEqual(row.status_code, 409)
        with patch.dict(
            os.environ,
            {
                "VIBEEVAL_AUTHORING_TRIAL_DATABASE_URL": "",
                "VIBEEVAL_AUTHORING_TRIAL_DB": self.factory.kw["bind"].url.database,
            },
        ):
            with (
                self.assertRaisesRegex(RunError, "TRIAL_DB"),
                trial.trial_factory(self.factory),
            ):
                self.fail("should not use application DB")

    def test_preflight_is_private_and_never_sends_selected_files_to_a_model(self):
        path = "/sources/" + self.source["id"] + "/preflight"
        payload = dict(kind="feature_extension", files=["src/math.py"], writable=[])
        with patch.object(agent.opencode, "run_turn") as turn:
            self.assertEqual(
                self.peer.post(self.other + path, json=payload).status_code, 404
            )
            reply = self.client.post(self.t + path, json=payload)
            self.assertEqual(reply.json()["level"], "needs_input")
            self.assertNotIn("increment", reply.text)
            self.assertEqual(
                self.client.post(
                    self.t + path, json={**payload, "files": ["unknown"]}
                ).status_code,
                422,
            )
            report = self.client.post(
                self.t + path, json={**payload, "writable": ["src/math.py"]}
            ).json()
            self.assertEqual(report["level"], "supported")
            self.body["kind"] = "feature_extension"
            self.body["selection"]["writable"] = ["src/math.py"]
            self.assertEqual(self.create()["content"]["scope"]["preflight"], report)
            turn.assert_not_called()

    def test_other_language_can_plan_but_cannot_confirm_unsupported_code(self):
        self.body["selection"]["files"] = ["README.md"]
        self.body["kind"] = "bug_fix"
        row = self.create()
        self.assertEqual(row["content"]["scope"]["preflight"]["level"], "draft")
        self.assertEqual(
            self.client.post(
                self.q + "/runs",
                json=dict(action="plan", request_key=key(), revision=1),
            ).status_code,
            202,
        )
