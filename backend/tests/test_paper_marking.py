"""Exercise the normal review endpoints using clearly identified offline score inputs."""

import os
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from examiner_paper_preview import preview
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin.stage_evaluation import rule_for
from app.db.models import ExamFlowAttempt, StageGradingJob
from app.exam_flow.types import digest
from app.grading.paper_rules import AnswerCriterion, PaperRule
from examples import r2_marking_worker as worker


class PaperRuleTests(unittest.TestCase):
    def test_text_rubric_uses_the_frozen_questions(self):
        questions = [{"id": "report"}]
        rule = PaperRule(
            questions_sha256=digest(questions),
            criteria=(
                AnswerCriterion(
                    key="coverage", maximum=100, label="覆盖度", answer_id="report"
                ),
            ),
        )
        phase = {
            "definition": {"capabilities": ["edit_answers"]},
            "questions": questions,
            "answers": {"report": {"value": "完整报告"}},
        }
        _, answers, lines, interview = rule.material({"phases": [phase]}, False)
        self.assertIsNone(interview)
        self.assertEqual(answers["report"], "完整报告")
        self.assertEqual(lines[0]["maximum"], 100)

    def test_objective_runner_requires_exact_version(self):
        meta = {
            "definition": "r2-custom-paper",
            "task_version": "test-v1",
            "image": "image",
            "objective_sha256": "a" * 64,
        }
        with (
            patch.dict(os.environ, {"VIBEEVAL_DATASETTE_GRADING_BUNDLE": "fixture"}),
            patch(
                "app.admin.stage_evaluation.load_rule",
                return_value={"fingerprint": "b" * 64},
            ) as loader,
        ):
            with self.assertRaises(HTTPException) as error:
                rule_for(meta)
            self.assertEqual(error.exception.status_code, 409)
            loader.assert_called_once_with("fixture", "test-v1", "image")


def create_sample(admin, app, order=("B-v2", "A-v2")):
    """Only used against an isolated test database; all scores below are fixture data."""
    login = admin.post(
        "/api/v1/admin/login",
        json={
            "username": "author",
            "password": os.environ["PAPER_PREVIEW_PASSWORD"],
        },
    )
    login.raise_for_status()
    result = admin.post(
        "/api/v1/admin/r2/rooms",
        json={
            "candidate_name": "评分验收（样例分数）",
            "admission_expires_at": int(time.time()) + 3600,
            "request_key": uuid4().hex,
            "paper": {
                "same_repository_only": True,
                "items": [{"question_version_id": v} for v in order],
            },
        },
    )
    result.raise_for_status()
    created = result.json()
    flow = app.state.exam_flow
    with TestClient(app, headers={"X-VibeEval-Request": "1"}) as candidate:
        candidate.get("/api/v1/sessions/current")
        admitted = candidate.post(
            "/api/v1/sessions/verify-token", json={"token": created["token"]}
        )
        admitted.raise_for_status()
        session = admitted.json()["session_id"]
        state = flow.current(session)
        state = flow.prepare(session, state["state_version"], "prepare")
        ids = []
        for version in order:
            stage = state["current_stage"]["id"]
            state = flow.start(
                session, stage, state["state_version"], "start-" + version
            )
            state = flow.finish_phase(
                session,
                state["current_phase"]["id"],
                state["state_version"],
                "finish-" + version,
            )
            phase = state["current_phase"]["id"]
            for q in flow.get_questions(session, phase):
                flow.save_answer(session, phase, q["id"], 0, version + q["title"])
            receipt = flow.submit(
                session,
                stage,
                flow.current(session)["state_version"],
                "submit-" + version,
            )
            sid = receipt["id"]
            ids.append(sid)
            endpoint = "/api/v1/admin/r2/submissions/" + sid + "/four-stage/materials"
            materials = admin.post(endpoint)
            materials.raise_for_status()
            meta = materials.json()["metadata"]
            with app.state.stage_resources.factory.begin() as db:
                job = db.get(StageGradingJob, sid)
                job.components = {
                    **job.components,
                    "objective": {
                        "status": "completed",
                        "score": 63,
                        "groups": [],
                        "submission_id": sid,
                        "rule_sha256": meta["objective_sha256"],
                        "snapshot_sha256": job.basis["code_sha256"],
                    },
                    "answers": {
                        "status": "suggested",
                        "suggestion": {
                            "review_note": "",
                            "questions": [
                                {
                                    "question_id": q,
                                    "marks": [
                                        {
                                            "criterion_id": "answer",
                                            "score": 8,
                                            "reason": "联调样例分数",
                                            "answer_quote": version,
                                        }
                                    ],
                                }
                                for q in ("q1", "q2")
                            ],
                        },
                    },
                    "process": {
                        "status": "suggested",
                        "suggestion": {"score": 7, "reason": "联调样例过程评价"},
                    },
                }
            state = flow.current(session)
    return created["room"]["id"], ids


@unittest.skipUnless(
    os.environ.get("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1",
    "requires isolated migrated PostgreSQL",
)
class PaperMarkingTests(unittest.TestCase):
    def test_worker_routes_pending_parts_independently_and_skips_reviewed_work(self):
        self.enterContext(
            patch.dict(
                os.environ,
                PAPER_PREVIEW_PASSWORD="fixture-password",
                VIBEEVAL_ROOM_TOKEN_KEY="k" * 64,
            )
        )
        app = preview()
        app.state.datasette_definition = app.state.examiner_exam_definition
        client = self.enterContext(TestClient(app, headers={"X-VibeEval-Request": "1"}))
        _, ids = create_sample(client, app)
        first, second = ids
        factory = app.state.stage_resources.factory
        with factory.begin() as db:
            row = db.get(StageGradingJob, second)
            row.components = {**row.components, "answers": {"status": "retryable"}}
            db.delete(db.get(StageGradingJob, first))
            attempt = db.scalar(
                select(ExamFlowAttempt).where(
                    ExamFlowAttempt.state_json["stages"].contains(
                        [{"receipt": {"id": first}}]
                    )
                )
            )
            session = attempt.session_id
            self.assertNotEqual(
                attempt.state_json["definition"]["version"],
                app.state.datasette_definition.version,
            )

        # Keep other tests' attempts in the same database out of these assertions.
        def pending():
            with factory() as db:
                return db.execute(
                    worker.pending_query(
                        app.state.datasette_definition.version, session
                    )
                ).all()

        self.assertEqual(pending(), [(first, True, True), (second, False, True)])
        with (
            patch.object(
                worker.stage_evaluation, "grade", side_effect=RuntimeError("offline")
            ) as grade,
            patch.object(worker.four_stage, "suggest") as suggest,
        ):
            self.assertEqual(worker.sweep(app, session_id=session), 2)
            self.assertEqual([c.args[1] for c in grade.call_args_list], [first])
            self.assertEqual([c.args[1] for c in suggest.call_args_list], ids)
        with factory.begin() as db:
            row = db.get(StageGradingJob, second)
            row.components = {**row.components, "answers": {"status": "needs_review"}}
        self.assertEqual(pending(), [(first, True, True)])
        with factory.begin() as db:
            row = db.get(StageGradingJob, second)
            row.components = {
                "examiner_review": {"final": None},
                "answers": {"status": "pending"},
            }
        self.assertEqual(pending(), [(first, True, True)])

    def test_ordered_reviews_and_atomic_publication(self):
        with patch.dict(
            os.environ,
            {
                "PAPER_PREVIEW_PASSWORD": "fixture-password",
                "VIBEEVAL_ROOM_TOKEN_KEY": "k" * 64,
            },
        ):
            app = preview()
            client = self.enterContext(
                TestClient(app, headers={"X-VibeEval-Request": "1"})
            )
            room_id, ids = create_sample(client, app)
            root = "/api/v1/admin/r2/submissions/"
            b, a = [root + sid + "/four-stage/" for sid in ids]

            def materials(path):
                response = client.post(path + "materials")
                response.raise_for_status()
                return response.json()

            def review(path, score, **extra):
                data = materials(path)
                return client.post(
                    path + "review",
                    json={
                        "revision": data["revision"],
                        "scores": {"process.total": score, **extra},
                        "reason": "核对样例文件与回答",
                    },
                )

            def publish(revision):
                return client.post(
                    b + "publish", json={"revision": revision, "confirm": True}
                )

            self.assertEqual(review(b, 6, **{"q1.answer": 10}).status_code, 422)
            self.assertEqual(review(b, 6).json()["final"], 85)
            partial = materials(a)["exam"]
            self.assertEqual([r["score"] for r in partial["stages"]], [85, None])
            self.assertEqual(publish(partial["revision"]).status_code, 409)
            rooms = "/api/v1/admin/r2/rooms"
            progress = client.get(f"{rooms}/{room_id}").json()["grading"]
            self.assertEqual(progress["graded"], 1)
            self.assertFalse(progress["published"])
            self.assertIsNone(progress["published_total"])
            self.assertEqual(progress["review_submission_id"], ids[1])
            self.assertEqual(review(a, 7).json()["final"], 86)
            ready = materials(b)["exam"]
            self.assertEqual(ready["total"], 171)
            self.assertEqual(publish(partial["revision"]).status_code, 409)
            result = publish(ready["revision"])
            self.assertEqual(result.json()["total"], 171)
            self.assertEqual(publish(ready["revision"]).json(), result.json())
            self.assertEqual(review(a, 9).status_code, 409)
            self.assertEqual(materials(a)["exam"]["publication"], result.json())
            listing = client.get(
                "/api/v1/admin/r2/rooms", params={"q": "评分验收"}
            ).json()
            grade = next(
                item["grading"] for item in listing["items"] if item["id"] == room_id
            )
            self.assertTrue(grade["published"])
            self.assertEqual(grade["graded"], 2)
            self.assertEqual(grade["published_total"], 171)
            self.assertEqual(client.get(f"{rooms}/{room_id}").json()["grading"], grade)

    def test_single_stage_requires_current_bindings_and_preserves_cap(self):
        with patch.dict(
            os.environ,
            {
                "PAPER_PREVIEW_PASSWORD": "fixture-password",
                "VIBEEVAL_ROOM_TOKEN_KEY": "k" * 64,
            },
        ):
            app = preview()
            client = self.enterContext(
                TestClient(app, headers={"X-VibeEval-Request": "1"})
            )
            _, (sid,) = create_sample(client, app, ("A-v2",))
            root = "/api/v1/admin/r2/submissions/" + sid + "/four-stage/"

            def materials():
                result = client.post(root + "materials")
                result.raise_for_status()
                return result.json()

            def save():
                return client.post(
                    root + "review",
                    json={
                        "revision": materials()["revision"],
                        "scores": {"process.total": 0},
                        "reason": "核对封顶",
                    },
                )

            def objective(**items):
                with app.state.stage_resources.factory.begin() as db:
                    row = db.get(StageGradingJob, sid)
                    row.components = {
                        **row.components,
                        "objective": {**row.components["objective"], **items},
                    }

            meta = materials()["metadata"]
            key = (meta["question_version_id"], meta["grading_ref"])
            rule = app.state.paper_rules[key]
            app.state.paper_rules[key] = rule.model_copy(
                update={"objective_sha256": "f" * 64}
            )
            self.assertEqual(client.post(root + "materials").status_code, 409)
            app.state.paper_rules[key] = rule
            objective(status="pending", score=None)
            self.assertEqual(save().status_code, 409)
            objective(status="completed", score=63, rule_sha256="0" * 64)
            self.assertEqual(save().status_code, 409)
            objective(rule_sha256=rule.objective_sha256, cap=50)
            review = save().json()
            self.assertEqual((review["raw"], review["final"]), (79, 50))
            revision = materials()["exam"]["revision"]
            del app.state.paper_rules[key]
            publication = {"confirm": True, "revision": revision}
            self.assertEqual(
                client.post(root + "publish", json=publication).status_code, 409
            )
            app.state.paper_rules[key] = rule
            result = client.post(root + "publish", json=publication)
            result.raise_for_status()
            self.assertEqual(result.json()["total"], 50)
            self.assertEqual(len(result.json()["stages"]), 1)
