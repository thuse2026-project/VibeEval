import os
import time
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.admin import rooms, stage_evaluation
from app.admin.accounts import hash_password
from app.db.models import ExamFlowAttempt, ExamGradePublication, ExamSession, Invitation
from app.db.session import get_session_factory
from app.exam_flow import ExamDefinition, ExamFlowService, PostgresFlowStore
from app.exams.postgres import PostgresEntryStore
from app.main import create_app


class FixtureResources:
    def prepare(self, context, definition, operation_id):
        pass

    def activate_phase(self, context, definition, operation_id):
        pass

    def close_phase(self, context, operation_id):
        pass

    def seal(self, context, definition, operation_id):
        return {
            "workspace_id": context.workspace_id,
            "reference": "fixture",
            "sha256": "a" * 64,
        }


class FixtureQuestions:
    def questions(self, context, reference):
        return []

    def validate_answer(self, context, question, value):
        raise ValueError("No questions in this fixture")


@unittest.skipUnless(
    os.environ.get("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1",
    "requires isolated migrated PostgreSQL",
)
class ExaminerRoomTests(unittest.TestCase):
    def test_history_pages_all_receipts_even_after_a_thousand_newer_entries(self):
        factory = get_session_factory()
        # Keep the large roster local to this transaction.
        with factory() as db:
            exam = uuid4().hex
            roster = [uuid4().hex for _ in range(1001)]
            db.execute(
                Invitation.__table__.insert(),
                [
                    dict(
                        token_hash=s * 2,
                        exam_id=exam,
                        exam_title="历史卷",
                        candidate_id=s,
                        candidate_name="同名考生",
                        duration_minutes=60,
                        expires_at=5000,
                    )
                    for s in roster
                ],
            )
            db.execute(
                ExamSession.__table__.insert(),
                [
                    dict(
                        session_id=s,
                        invitation_hash=s * 2,
                        browser_hash=s * 2,
                        admitted_at=i,
                        exam_mode="multi_stage",
                    )
                    for i, s in enumerate(roster)
                ],
            )
            attempts = []
            for i, sid in enumerate(roster):
                # Oldest admission submits last. Exercise equal timestamps, a
                # second receipt in the same attempt and in-progress attempts.
                stages = [{"definition": {"title": "未完"}, "receipt": None}]
                if i < 20:
                    stages.append(
                        {
                            "definition": {"title": "审阅"},
                            "receipt": {
                                "id": f"s{i:02}",
                                "kind": "text",
                                "submitted_at": 9000 if not i else 8000,
                                "close_reason": "manual",
                            },
                        }
                    )
                if not i:
                    stages.append(
                        {
                            "definition": {"title": "拓展"},
                            "receipt": {
                                "id": "last",
                                "kind": "code",
                                "submitted_at": 9100,
                                "close_reason": "manual",
                            },
                        }
                    )
                attempts.append(
                    dict(
                        session_id=sid,
                        attempt_id=sid,
                        revision=1,
                        state_json=dict(
                            id=sid,
                            session_id=sid,
                            revision=1,
                            stages=stages,
                            definition={"key": "r2-custom-paper"},
                        ),
                    )
                )
            db.execute(ExamFlowAttempt.__table__.insert(), attempts)
            db.add(
                ExamGradePublication(
                    session_id=roster[0],
                    record={
                        "stages": [
                            {"submission_id": "s00", "score": 95},
                            {"submission_id": "last", "score": 0},
                        ],
                        "total": 95,
                    },
                )
            )
            db.flush()
            request = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(
                        stage_resources=SimpleNamespace(
                            factory=lambda: nullcontext(db)
                        ),
                    )
                )
            )

            def read(page, kind="all"):
                return stage_evaluation.submissions(
                    request, page, exam, kind, SimpleNamespace(username="examiner")
                )

            first = read(1)
            self.assertEqual(first["total"], 21)
            last, second, unpublished = first["items"][:3]
            self.assertEqual((last["stage_number"], last["stage_count"]), (3, 3))
            self.assertEqual(last["published_score"], 0)
            self.assertEqual(second["published_score"], 95)
            self.assertIsNone(unpublished["published_score"])
            self.assertNotIn("session_id", last)
            self.assertNotIn("record", last)
            ids = [r["submission_id"] for r in first["items"] + read(2)["items"]]
            self.assertEqual(
                ids, ["last", "s00"] + [f"s{i:02}" for i in range(19, 0, -1)]
            )
            self.assertEqual(read(3)["total"], 21)
            self.assertEqual(read(3)["items"], [])
            self.assertEqual(read(1, "text")["total"], 20)
            self.assertEqual(read(1, "code")["items"][0]["title"], "拓展")

    def test_create_admit_finish_and_lock(self):
        factory = get_session_factory()
        flow = ExamFlowService(
            PostgresFlowStore(factory), FixtureQuestions(), FixtureResources()
        )
        app = create_app(
            accounts={
                "examiner": {
                    "name": "Examiner",
                    "password_hash": hash_password("fixture-password"),
                },
                "other": {
                    "name": "Other",
                    "password_hash": hash_password("other-password"),
                },
            },
            entry_store=PostgresEntryStore(factory),
            exam_flow=flow,
            agent_enabled=False,
        )
        app.state.stage_resources = SimpleNamespace(factory=factory)
        app.state.examiner_exam_definition = ExamDefinition.model_validate(
            {
                "key": "fixture",
                "version": "v1",
                "title": "Fixture test",
                "stages": [
                    {
                        "key": "one",
                        "title": "Code",
                        "task_version": "task",
                        "resource_ref": "fixture",
                        "submission_kind": "code",
                        "phases": [
                            {"key": "work", "title": "Code", "duration_seconds": 60}
                        ],
                    }
                ],
            }
        )
        header = {"X-VibeEval-Request": "1"}
        endpoint = "/api/v1/admin/r2/rooms"
        entry = "/api/v1/sessions"
        with patch.dict(os.environ, {"VIBEEVAL_ROOM_TOKEN_KEY": "f" * 64}):
            with (
                TestClient(app, headers=header) as admin,
                TestClient(app, headers=header) as candidate,
            ):
                self.assertEqual(candidate.get(endpoint).status_code, 401)
                result = admin.post(
                    "/api/v1/admin/login",
                    json={"username": "examiner", "password": "fixture-password"},
                )
                self.assertEqual(result.status_code, 200, result.text)
                listing = admin.get(endpoint)
                self.assertEqual(listing.status_code, 200, listing.text)
                origin = listing.json()["meta"]["current_template"]
                body = {
                    "candidate_name": "Fixture",
                    "admission_expires_at": int(time.time()) + 120,
                    "template_version": origin["version"],
                    "request_key": uuid4().hex,
                }
                switched = admin.post(
                    endpoint, json=body, headers={"X-VibeEval-Examiner": "other"}
                )
                self.assertEqual(switched.status_code, 401)
                self.assertEqual(
                    admin.get(endpoint).json()["items"], listing.json()["items"]
                )
                admin.headers["X-VibeEval-Examiner"] = "examiner"
                result = admin.post(endpoint, json=body)
                self.assertEqual(result.status_code, 200, result.text)
                created = result.json()
                self.assertEqual(admin.post(endpoint, json=body).json(), created)
                self.assertEqual(
                    admin.post(
                        endpoint, json={**body, "candidate_name": "Other"}
                    ).status_code,
                    409,
                )
                path = endpoint + "/" + created["room"]["id"]
                self.assertEqual(
                    admin.post(path + "/token").json()["token"], created["token"]
                )
                self.assertNotIn(created["token"], admin.get(endpoint).text)
                self.assertEqual(
                    candidate.post(
                        "/api/v1/admin/login",
                        json={"username": "other", "password": "other-password"},
                    ).status_code,
                    200,
                )
                self.assertEqual(candidate.get(endpoint).json()["items"], [])
                self.assertEqual(candidate.get(path).status_code, 404)
                for examiner in (admin, candidate):
                    overview = examiner.get(
                        "/api/v1/admin/overview",
                        params={"exam_id": created["room"]["id"]},
                    )
                    self.assertEqual(overview.status_code, 200)
                    self.assertEqual(overview.json()["total"], 0)
                self.assertEqual(candidate.post(path + "/token").status_code, 404)
                self.assertEqual(
                    candidate.get(
                        endpoint, params={"cursor": created["room"]["id"]}
                    ).status_code,
                    422,
                )
                candidate.get(entry + "/current")
                app.state.examiner_exam_definition = (
                    app.state.examiner_exam_definition.model_copy(
                        update={"version": "v2"}
                    )
                )
                result = candidate.post(
                    entry + "/verify-token", json={"token": created["token"]}
                )
                self.assertEqual(result.status_code, 200, result.text)
                sid = result.json()["session_id"]
                self.assertEqual(flow.store.load(sid).definition.version, "v1")
                self.assertEqual(admin.post(path + "/token").status_code, 409)
                state = flow.current(sid)
                state = flow.prepare(sid, state["state_version"], "prepare")
                stage = state["current_stage"]["id"]
                state = flow.start(sid, stage, state["state_version"], "start")
                self.assertEqual(admin.get(path).json()["exam_status"], "in_progress")
                review_path = path + "/stages/" + stage
                self.assertEqual(admin.get(review_path).status_code, 409)
                receipt = flow.submit(sid, stage, state["state_version"], "submit")
                self.assertEqual(admin.get(path).json()["exam_status"], "completed")
                self.assertEqual(
                    candidate.get(review_path + "/timeline").status_code, 404
                )
                submissions = "/api/v1/admin/r2/submissions"
                params = {"exam_id": created["room"]["id"]}
                self.assertEqual(
                    candidate.get(submissions, params=params).json()["total"], 0
                )
                self.assertEqual(
                    admin.get(submissions, params=params).json()["total"], 1
                )
                sheet_path = f"{submissions}/{receipt['id']}/answer-sheet"
                self.assertEqual(candidate.get(sheet_path).status_code, 404)
                self.assertEqual(admin.get(sheet_path).status_code, 409)
                materials_path = f"{submissions}/{receipt['id']}/four-stage/materials"
                self.assertEqual(candidate.post(materials_path).status_code, 404)
                self.assertEqual(admin.post(materials_path).status_code, 409)
                self.assertEqual(
                    admin.get(review_path + "/timeline").json()["items"], []
                )
                report = {
                    "state": "scored",
                    "revision": "a" * 64,
                    "subjective": 20,
                    "maximum": 30,
                    "objective": {"score": 35, "cap": 50},
                }
                review = {
                    "action": "adjust",
                    "delta": 3,
                    "reason": "Evidence checked",
                    "score_revision": report["revision"],
                    "request_key": "review",
                }
                with patch.object(rooms, "scores", return_value=report):
                    self.assertEqual(
                        admin.post(
                            review_path + "/review", json={**review, "reason": " "}
                        ).status_code,
                        422,
                    )
                    result = admin.post(review_path + "/review", json=review)
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(result.json()["score"]["final"], 50)
                    self.assertEqual(result.json()["score"]["raw"], 58)
                    self.assertEqual(
                        admin.post(review_path + "/review", json=review).json(),
                        result.json(),
                    )
                    self.assertEqual(
                        admin.post(
                            review_path + "/review",
                            json={**review, "request_key": "another"},
                        ).status_code,
                        409,
                    )
                    self.assertEqual(
                        admin.get(review_path).json()["decision"], result.json()
                    )
                with self.assertRaisesRegex(Exception, "该题复核已锁定"):
                    with rooms.grade_write(
                        type("Resources", (), {"factory": factory})(),
                        created["room"]["id"],
                        receipt["id"],
                    ):
                        self.fail("locked")
