"""Regression tests for the flat model response and immutable grading evidence."""

import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from app.admin import four_stage
from app.db.models import ExamGradePublication
from app.grading.four_worker import propose, propose_process, validate_text
from app.grading.interview import Rubric


class FourStageMarkTests(unittest.TestCase):
    def test_published_fixed_paper_keeps_original_scores_after_jobs_are_retired(self):
        rows = [
            {"title": key, "score": score}
            for key, score in zip(four_stage.STAGES, (86, 75, 0, 90), strict=True)
        ]
        record = dict(
            stages=rows,
            revision="a" * 64,
            total=251,
            examiner="original",
            published_at=1,
        )
        db = MagicMock()
        db.get.return_value = ExamGradePublication(session_id="old-room", record=record)
        result = four_stage.exam_state(db, "old-room")
        self.assertEqual(result, {**record, "ready": True, "publication": record})
        db.get.assert_called_once_with(ExamGradePublication, "old-room")
        db.scalar.assert_not_called()

    def test_process_response_supports_old_and_current_examiners(self):
        ref = {"event_id": "evt"}
        claims = [{"text": "A", "evidence": [ref]}, {"text": "B", "evidence": [ref]}]
        for values in (claims, []):
            stored = {"suggestion": {"claims": values, "review_note": "复核"}}
            view = four_stage.process_for_examiner(stored)["suggestion"]
            self.assertEqual(view["claims"], values)
            self.assertEqual(view["evidence"], [ref] if values else [])
            self.assertEqual(view["reason"], "A\nB\n复核" if values else "复核")
            self.assertNotIn("evidence", stored["suggestion"])
        legacy = {"suggestion": {"reason": "旧记录", "evidence": [ref]}}
        self.assertEqual(four_stage.process_for_examiner(legacy), legacy)

    def test_process_suggestion_rejects_unknown_evidence_without_writing(self):
        job = SimpleNamespace(components={"process": {"status": "pending"}})
        db = MagicMock()
        db.get.side_effect = lambda model, *args, **kwargs: (
            None if model is ExamGradePublication else job
        )
        factory = MagicMock(return_value=nullcontext(db))
        factory.begin.side_effect = lambda: nullcontext(db)
        payload = {
            "content": {
                "artifact": {
                    "evidence": {
                        "coding_phase_id": "code",
                        "sequence": 1,
                        "completeness": "complete",
                    }
                }
            }
        }
        loaded = (
            {"session_id": "exam", "submission_id": "sample"},
            payload,
            SimpleNamespace(factory=factory),
            None,
            None,
            None,
            [],
            object(),
        )
        client = SimpleNamespace(complete=AsyncMock())
        facts = [
            {
                "id": "kept",
                "kind": "message",
                "actor": "candidate",
                "data": {"text": "核对边界"},
            }
        ]
        with patch("app.grading.four_worker.page", return_value=(facts, None)):
            for ref in ("missing", "kept"):
                client.complete.return_value = {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "score": 7,
                                        "claims": [
                                            {
                                                "text": "有边界检查",
                                                "evidence": [{"event_id": ref}],
                                            }
                                        ],
                                    }
                                )
                            }
                        }
                    ]
                }
                if ref == "missing":
                    with self.assertRaises(HTTPException):
                        propose_process(loaded, client)
                    self.assertEqual(job.components["process"]["status"], "pending")
                else:
                    result = propose_process(loaded, client)
                    self.assertEqual(result["suggestion"]["score"], 7)
                    self.assertEqual(
                        result["suggestion"]["claims"][0]["evidence"],
                        [{"event_id": "kept"}],
                    )

    def test_fixed_answer_scores_are_taken_only_from_verified_model_scores(self):
        rubric = [
            {"key": "q1.check", "maximum": 10, "group": "answers"},
            {"key": "process.total", "maximum": 10, "group": "process"},
        ]
        component = {
            "status": "suggested",
            "suggestion": {
                "questions": [
                    {
                        "question_id": "q1",
                        "marks": [{"criterion_id": "check", "score": 8}],
                    }
                ]
            },
        }
        assert four_stage.fixed_answer_scores(component, rubric) == {"q1.check": 8}
        assert (
            four_stage.fixed_answer_scores(
                {**component, "status": "needs_review"}, rubric
            )
            is None
        )
        component["suggestion"]["questions"][0]["marks"][0]["score"] = 11
        assert four_stage.fixed_answer_scores(component, rubric) is None

    criteria = [dict(key="R1.trigger", maximum=15, answer_id="findings")]
    answers = {"findings": {"reports": [{"trigger": "先查询，再写入，然后重复查询"}]}}

    def evaluate(self, **override):
        mark = dict(
            key="R1.trigger", score=15, reason="明确列出触发顺序", quote="再写入"
        )
        return validate_text(
            json.dumps({"marks": [{**mark, **override}], "review_note": ""}),
            self.criteria,
            self.answers,
        )

    def test_verbatim_report_field(self):
        self.assertEqual(self.evaluate()["marks"][0]["score"], 15)

    def test_unknown_key_overflow_and_invented_quote(self):
        for override in [dict(key="R1.other"), dict(score=16), dict(quote="伪造引文")]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.evaluate(**override)

    def test_text_keys_cannot_opt_in_to_coding_evidence(self):
        key = "q1.check"
        raw = dict(
            marks=[
                dict(
                    key=key,
                    score=5,
                    quote="实答",
                    reason="命中",
                    evidence=[{"event_id": "invented"}],
                )
            ],
            review_note="",
        )
        with self.assertRaisesRegex(ValueError, "UNEXPECTED_EVIDENCE"):
            validate_text(
                json.dumps(raw),
                [dict(key=key, maximum=10, answer_id="q1")],
                {"q1": "实答"},
            )

    def test_passage_identity_requires_the_same_sealed_answer(self):
        from app.grading import answer_passages

        criteria = [dict(key="q1.m1", maximum=4, answer_id="q1")]
        answers = {"q1": "保留空格。\n `x` 为 1。", "q2": "无关作答"}
        passages = answer_passages.index(answers)

        def response(key, **extra):
            raw = dict(
                marks=[dict(key="q1.m1", score=3, reason="复核", passage=key, **extra)],
                review_note="",
            )
            return validate_text(
                answer_passages.resolve(json.dumps(raw), criteria, passages),
                criteria,
                answers,
            )

        self.assertEqual(response("q1.002")["marks"][0]["quote"], " `x` 为 1。")
        for passage in ("q2.001", "q1.999", "伪造回答", "", False, 1):
            with self.subTest(passage=passage), self.assertRaises(ValueError):
                response(passage)
        with self.assertRaises(ValueError):
            response("q1.001", quote="伪造")
        answers["q1"] = " "
        passages = answer_passages.index(answers)
        with self.assertRaisesRegex(ValueError, "EMPTY_ANSWER"):
            response("")

    def test_admitted_text_contract_locates_quotes_and_freezes_retries(self):
        from app.grading import answer_passages

        row = SimpleNamespace(basis={}, components={"answers": {"status": "pending"}})
        db = MagicMock()
        db.get.return_value = row
        db.scalar.return_value = dict(worker=dict(prompt=answer_passages.VERSION))
        resources = SimpleNamespace(
            factory=SimpleNamespace(begin=lambda: nullcontext(db))
        )
        meta = dict(
            submission_id="a",
            definition="r2-custom-paper",
            question_version_id="old",
            task_version="auth-version",
        )
        loaded = (
            meta,
            {},
            resources,
            {},
            [],
            {"q1": "甲。乙。"},
            [dict(key="q1.m1", maximum=3, group="answers", answer_id="q1")],
            None,
        )
        data = dict(
            marks=[dict(key="q1.m1", score=2, reason="依据", passage="q1.002")],
            review_note="",
        )
        client = SimpleNamespace(
            complete=AsyncMock(
                side_effect=[
                    {},
                    {"choices": [{"message": {"content": json.dumps(data)}}]},
                ]
            )
        )
        first = propose(loaded, client)
        self.assertEqual(first["status"], "retryable")
        self.assertEqual(
            first["worker_binding"]["prompt_version"], answer_passages.VERSION
        )
        db.scalar.return_value = None
        final = propose(loaded, client)
        self.assertEqual(final["worker_binding"], first["worker_binding"])
        self.assertEqual(final["status"], "suggested")
        self.assertEqual(final["suggestion"]["marks"][0]["quote"], "乙。")
        self.assertEqual(
            client.complete.call_args_list[0], client.complete.call_args_list[1]
        )

    def test_text_prompt_retries_preserve_initial_contract(self):
        from app.grading import four_worker as worker

        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                row = SimpleNamespace(
                    basis={}, components={"answers": {"status": "pending"}}
                )
                db = MagicMock()
                db.get.return_value = row
                resources = SimpleNamespace(
                    factory=SimpleNamespace(begin=lambda: nullcontext(db))
                )
                meta = {
                    "submission_id": "trial",
                    "definition": "r2-four-stage" if legacy else "r2-custom-paper",
                }
                loaded = (
                    meta,
                    {},
                    resources,
                    {},
                    [],
                    self.answers,
                    [dict(**self.criteria[0], group="answers")],
                    None,
                )
                answer = self.evaluate()
                response = {"choices": [{"message": {"content": json.dumps(answer)}}]}
                client = SimpleNamespace(complete=AsyncMock(side_effect=[{}, response]))
                retry = propose(loaded, client)
                assert retry["status"] == "retryable"
                original = client.complete.call_args.args[0]
                assert original["messages"][0]["content"] == (
                    worker.SYSTEM if legacy else worker.TEXT_SYSTEM
                )
                config = json.loads(original["messages"][1]["content"])["output_schema"]
                mark = config["$defs"]["TextMark" if legacy else "AnswerMark"]
                assert mark["properties"]["evidence"]["maxItems"] == (
                    32 if legacy else 0
                )
                # Simulate a v2 custom job already in-flight at the upgrade.
                meta["definition"] = "r2-custom-paper"
                result = propose(loaded, client)
                assert result["status"] == "suggested"
                assert result["worker_binding"] == retry["worker_binding"]
                assert client.complete.call_args.args[0] == original

    def test_interview_with_unverified_citations_never_offers_a_score(self):
        questions = ["q1", "q2"]
        rule = Rubric(
            version="test",
            prompt_version="test",
            task_version="test",
            questions_sha256="a" * 64,
            questions={
                q: {"check": dict(maximum=10, anchor="核对", evidence_required=True)}
                for q in questions
            },
        )
        row = SimpleNamespace(basis={}, components={"answers": {"status": "pending"}})
        db = MagicMock()
        db.get.return_value = row
        resources = SimpleNamespace(
            factory=SimpleNamespace(begin=lambda: nullcontext(db))
        )
        criteria = [
            dict(key=q + ".check", maximum=10, group="answers", answer_id=q)
            for q in questions
        ]
        flat = dict(
            marks=[
                dict(key=c["key"], score=5, quote="测试", reason="核对结果")
                for c in criteria
            ],
            review_note="",
        )
        client = SimpleNamespace(
            complete=AsyncMock(
                return_value={"choices": [{"message": {"content": json.dumps(flat)}}]}
            )
        )
        exported = dict(
            files=[],
            content={
                "artifact": {
                    "evidence": dict(
                        coding_phase_id="phase_test",
                        sequence=0,
                        completeness="complete",
                    )
                }
            },
        )
        loaded = (
            {"submission_id": "test"},
            exported,
            resources,
            {},
            questions,
            {q: "测试" for q in questions},
            criteria,
            rule,
        )
        with (
            patch("app.grading.four_worker.page", return_value=([], None)),
            patch("app.admin.stage_evaluation.rule_for", return_value={"baseline": {}}),
        ):
            for status in ("retryable", "needs_review"):
                result = propose(loaded, client)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["attempts"][-1]["failure"], "EVIDENCE_REQUIRED")
                self.assertIsNone(result["suggestion"])


class EvidenceReviewTests(unittest.TestCase):
    def setUp(self):
        self.key = "process.total"
        self.rubric = [
            dict(
                key="q1.check",
                maximum=10,
                group="answers",
                answer_id="q1",
                evidence_required=True,
            ),
            dict(
                key=self.key,
                maximum=10,
                group="process",
                answer_id="",
                evidence_required=True,
            ),
        ]
        self.row = SimpleNamespace(
            basis={"evidence": {"completeness": "partial"}},
            components={
                "objective": {"score": 49, "cap": 50, "status": "completed"},
                "answers": {
                    "status": "suggested",
                    "suggestion": {
                        "questions": [
                            {
                                "question_id": "q1",
                                "marks": [{"criterion_id": "check", "score": 4}],
                            }
                        ]
                    },
                },
            },
        )
        self.db = MagicMock()
        self.db.get.side_effect = lambda model, *args, **kw: (
            None if model is ExamGradePublication else self.row
        )
        self.db.scalar.return_value = SimpleNamespace(
            state_json={
                "status": "completed",
                "stages": [
                    {"definition": {"key": k, "title": k}, "receipt": {"id": k}}
                    for k in four_stage.STAGES
                ],
            }
        )
        factory = SimpleNamespace(begin=lambda: nullcontext(self.db))
        self.loaded = (
            {"session_id": "test"},
            {"files": [{"path": "tests/test_candidate.py"}]},
            SimpleNamespace(factory=factory),
            {},
            [],
            {},
            self.rubric,
            SimpleNamespace(
                questions={"q1": {"check": SimpleNamespace(evidence_required=True)}}
            ),
        )

    def save(self, score, **fields):
        body = four_stage.Review(
            revision=four_stage.revision(self.row, self.rubric),
            scores={self.key: score},
            reason="复核冻结测试",
            gap_reviewed=True,
            **fields,
        )
        with patch.object(four_stage, "load", return_value=self.loaded):
            return four_stage.review(
                None, "test", body, SimpleNamespace(username="test")
            )

    def test_manual_recovery_after_two_unavailable_attempts_unlocks_review(self):
        from fastapi.testclient import TestClient

        from app.admin.router import current_session
        from app.llm.config import LLMError
        from app.main import create_app

        qids = ("q1", "q2")
        rubric = [
            dict(key=qid + ".check", maximum=10, group="answers", answer_id=qid)
            for qid in qids
        ]
        rule = Rubric(
            version="test",
            prompt_version="test",
            task_version="test",
            questions_sha256="a" * 64,
            questions={
                qid: {"check": dict(maximum=10, anchor="核对", evidence_required=True)}
                for qid in qids
            },
        )
        self.row.basis = {"evidence": {"completeness": "complete"}}
        self.row.components = {
            "objective": {"score": 70, "status": "completed"},
            "answers": {"status": "pending"},
        }
        factory = MagicMock(return_value=nullcontext(self.db))
        factory.begin.side_effect = lambda: nullcontext(self.db)
        loaded = (
            {"session_id": "test", "submission_id": "sample"},
            {
                "files": [],
                "content": {
                    "artifact": {
                        "evidence": {
                            "coding_phase_id": "phase_test",
                            "sequence": 1,
                            "completeness": "complete",
                        }
                    }
                },
            },
            SimpleNamespace(factory=factory),
            {},
            list(qids),
            {qid: "已核对测试结果" for qid in qids},
            rubric,
            rule,
        )
        response = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "marks": [
                                    dict(
                                        key=c["key"],
                                        score=7,
                                        reason="核对记录",
                                        quote="测试结果",
                                        evidence=[{"event_id": "event_test"}],
                                    )
                                    for c in rubric
                                ],
                                "review_note": "",
                            }
                        )
                    }
                }
            ]
        }
        model = SimpleNamespace(
            complete=AsyncMock(
                side_effect=[
                    LLMError(503, "model temporarily unavailable"),
                    LLMError(503, "model temporarily unavailable"),
                    response,
                ]
            )
        )
        app = create_app({})
        app.dependency_overrides[current_session] = lambda: SimpleNamespace(
            username="test"
        )
        prefix = "/api/v1/admin/r2/submissions/sample/four-stage"
        with (
            TestClient(app, headers={"X-VibeEval-Request": "1"}) as client,
            patch.object(four_stage, "load", return_value=loaded),
            patch("app.grading.four_worker.LLMClient", return_value=model),
            patch(
                "app.grading.four_worker.page",
                return_value=([{"id": "event_test"}], None),
            ),
            patch("app.admin.stage_evaluation.rule_for", return_value={"baseline": {}}),
        ):

            def post(path, payload=None):
                return client.post(prefix + path, json=payload or {})

            self.assertEqual(post("/suggest").json()["status"], "retryable")
            failed = post("/suggest").json()
            self.assertEqual(failed["status"], "needs_review")
            self.assertEqual(
                [a["failure"] for a in failed["attempts"]], ["MODEL_UNAVAILABLE"] * 2
            )
            material = post("/materials").json()
            self.assertIsNone(material["fixed_answers"])
            self.assertEqual(material["retry_unavailable_after"], 2)
            review = {
                "revision": material["revision"],
                "scores": {self.key: 6},
                "reason": "核对依据",
            }
            self.assertEqual(post("/review", review).status_code, 409)
            self.assertEqual(post("/suggest").json(), failed)
            self.assertEqual(
                post("/suggest", {"retry_unavailable_after": 3}).json(), failed
            )
            self.assertEqual(model.complete.await_count, 2)

            recovered = post("/suggest", {"retry_unavailable_after": 2}).json()
            self.assertEqual(recovered["status"], "suggested")
            self.assertEqual(recovered["attempts"][:2], failed["attempts"])
            self.assertIsNone(recovered["attempts"][2]["failure"])
            self.assertEqual(
                post("/suggest", {"retry_unavailable_after": 2}).json(), recovered
            )
            self.assertEqual(model.complete.await_count, 3)
            material = post("/materials").json()
            self.assertIsNone(material["retry_unavailable_after"])
            self.assertEqual(material["fixed_answers"], {"q1.check": 7, "q2.check": 7})
            saved = post("/review", {**review, "revision": material["revision"]})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["final"], 90)

    def test_hold_survives_reload_and_verified_manual_source_can_resolve_it(self):
        result = self.save(
            None, evidence_notes={self.key: "运行记录不完整，待核查测试文件"}
        )
        self.assertIsNone(result["final"])
        self.assertFalse(four_stage.exam_state(self.db, "test")["ready"])
        result = self.save(
            3,
            evidence_notes={self.key: "新增的断言覆盖已复现的故障"},
            evidence_refs={self.key: "file:tests/test_candidate.py"},
        )
        self.assertEqual((result["raw"], result["cap"], result["final"]), (56, 50, 50))
        self.assertEqual(result["scores"]["q1.check"], 4)
        self.assertTrue(four_stage.exam_state(self.db, "test")["ready"])
        self.assertIsNone(self.row.components["review_history"][0]["final"])

    def test_examiner_cannot_override_ai_answer_score(self):
        body = four_stage.Review(
            revision=four_stage.revision(self.row, self.rubric),
            scores={"q1.check": 10, self.key: 3},
            reason="试图覆盖 AI 问答分",
            gap_reviewed=True,
        )
        with (
            patch.object(four_stage, "load", return_value=self.loaded),
            self.assertRaises(HTTPException) as error,
        ):
            four_stage.review(None, "test", body, SimpleNamespace(username="test"))
        self.assertEqual(error.exception.status_code, 422)

    def test_blanket_acknowledgement_or_unknown_material_cannot_close_gap(self):
        for fields in [
            {},
            {"evidence_notes": {self.key: "已复核"}},
            {
                "evidence_notes": {self.key: "已复核"},
                "evidence_refs": {self.key: "file:other.py"},
            },
        ]:
            with self.subTest(fields=fields), self.assertRaises(HTTPException):
                self.save(3, **fields)
