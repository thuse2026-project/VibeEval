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
            reason=fields.pop("reason", "复核冻结测试"),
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
            partial = post("/review", review)
            self.assertEqual(partial.status_code, 200, partial.text)
            self.assertIsNone(partial.json()["final"])
            material = post("/materials").json()
            self.assertEqual(material["components"]["process_review"], partial.json())
            self.assertNotIn("examiner_review", material["components"])
            self.assertFalse(material["exam"]["ready"])
            self.assertEqual(material["retry_unavailable_after"], 2)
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
            self.assertNotIn("process_review", self.row.components)
            self.assertEqual(self.row.components["review_history"][-1], partial.json())
            material = post("/materials").json()
            updated = post(
                "/review",
                {
                    **review,
                    "revision": material["revision"],
                    "scores": {self.key: 8},
                    "reason": "补充核对后改分",
                },
            )
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["final"], 92)
            self.assertEqual(self.row.components["review_history"][-1], saved.json())
            current = post("/materials").json()["components"]["examiner_review"]
            self.assertEqual(current, updated.json())
            stale = post("/review", {**review, "revision": material["revision"]})
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(self.row.components["examiner_review"], current)

    def test_save_and_replace_hold_before_objective_finishes(self):
        self.row.components["objective"] = {"status": "pending", "score": None}
        held = self.save(None, evidence_notes={self.key: "需核对操作记录"})
        self.assertIsNone(held["final"])
        saved = self.save(
            0,
            evidence_notes={self.key: "已核对代码"},
            evidence_refs={self.key: "file:tests/test_candidate.py"},
        )
        self.assertEqual(saved["scores"][self.key], 0)
        self.assertIsNone(saved["raw"])
        self.assertEqual(self.row.components["process_review"], saved)
        self.assertEqual(self.row.components["review_history"], [held])
        self.assertFalse(four_stage.exam_state(self.db, "test")["ready"])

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

    def test_examiner_resolves_only_missing_answer_marks_before_publication(self):
        self.row.basis["evidence"]["completeness"] = "complete"
        self.loaded[5]["q1"] = "我对照测试文件核对了输出。"
        component = self.row.components["answers"]
        self.rubric.append(
            dict(
                key="q1.goal",
                maximum=4,
                group="answers",
                answer_id="q1",
                evidence_required=False,
            )
        )
        self.loaded[-1].questions["q1"]["goal"] = SimpleNamespace(
            evidence_required=False
        )
        marks = component["suggestion"]["questions"][0]["marks"]
        component["status"] = "needs_review"
        marks[0]["score"] = None
        marks.append(dict(criterion_id="goal", score=1))
        plan = four_stage.answer_review_plan(component, self.rubric)
        self.assertEqual(plan, {"q1.goal": 1, "q1.check": None})
        held = self.save(4)
        self.assertIsNone(held["final"])
        for invalid in [{"q1.goal": 3}, {"q1.check": 11}, {"q1.check": 1}]:
            with self.subTest(invalid=invalid), self.assertRaises(HTTPException):
                self.save(4, reviewed_answers=invalid)
        resolved = self.save(4, reviewed_answers={"q1.check": 0})
        self.assertEqual(resolved["scores"], {"q1.goal": 1, "q1.check": 0, self.key: 4})
        self.assertEqual(resolved["final"], 50)
        self.assertEqual(resolved["raw"], 54)
        self.assertIsNone(marks[0]["score"])
        state = four_stage.exam_state(self.db, "test")
        self.assertTrue(state["ready"])
        self.assertFalse(any(stage["needs_review"] for stage in state["stages"]))
        with self.assertRaises(HTTPException):
            self.save(4)
        amended = self.save(
            4,
            reviewed_answers={"q1.check": 2},
            evidence_refs={"q1.check": "file:tests/test_candidate.py"},
        )
        self.assertEqual(amended["raw"], 56)
        self.assertEqual(self.row.components["review_history"][-1], resolved)
        self.assertIsNone(self.save(4, reviewed_answers={})["final"])
        self.assertFalse(four_stage.exam_state(self.db, "test")["ready"])

    def test_reason_only_for_a_new_score_different_from_the_reference(self):
        self.row.basis["evidence"]["completeness"] = "complete"
        self.row.components["process"] = {"suggestion": {"score": 2}}
        self.assertEqual(self.save(2, reason="")["reason"], "")
        with self.assertRaises(HTTPException) as error:
            self.save(8, reason="  ")
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.row.components["examiner_review"]["scores"][self.key], 2)
        self.assertEqual(self.save(8, reason="核对新增测试")["reason"], "核对新增测试")
        self.assertEqual(self.save(8, reason="")["reason"], "核对新增测试")
        with self.assertRaises(HTTPException):
            self.save(0, reason="")
        self.assertEqual(self.save(2, reason="")["reason"], "")

    def test_whole_answer_note_requires_confirmation_and_preserves_ai_marks(self):
        self.row.basis["evidence"]["completeness"] = "complete"
        component = self.row.components["answers"]
        component.update(status="needs_review")
        component["suggestion"]["review_note"] = "请核对封存答案。"
        self.assertIsNone(self.save(3)["final"])
        resolved = self.save(3, reviewed_answers={}, confirm_answer_marks=True)
        self.assertTrue(resolved["confirm_answer_marks"])
        self.assertEqual(resolved["scores"]["q1.check"], 4)
        self.assertEqual(resolved["raw"], 56)
        self.assertTrue(four_stage.exam_state(self.db, "test")["ready"])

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
