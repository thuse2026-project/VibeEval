"""Self-selected paper creation and recovery through both authenticated HTTP APIs."""

import os
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from exam_flow_support import Questions, Resources, definition
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.admin.accounts import hash_password
from app.db.session import get_session_factory
from app.exam_flow import ExamFlowService, PostgresFlowStore
from app.exam_flow.types import PaperStageDefinition
from app.exams.postgres import PostgresEntryStore
from app.grading.stage_jobs import create_job
from app.main import create_app


class SampleBank:
    def __init__(self):
        base = definition().stages[2].model_dump()
        self.stages = {
            key: PaperStageDefinition.model_validate(
                {
                    **base,
                    "question_version_id": key,
                    "title": f"业务拓展 {key}",
                    "kind": "feature_extension",
                    "task_version": key,
                    "repository_id": "other" if key == "C" else "sample",
                    "source_commit": str(i) * 40,
                    "grading_ref": f"private-rule-{key}",
                    "resource_ref": f"sample-code-{key}",
                }
            )
            for i, key in enumerate(("A", "B", "C"), 1)
        }
        self.stages["preparing"] = None

    def resolve_versions(self, db, examiner, versions):
        return {
            v: self.stages[v]
            for v in versions
            if v in self.stages
            and (examiner == "author" or v in {"B", "C", "B-v2", "C-v2"})
        }


class GradingBindingTests(unittest.TestCase):
    def test_rejects_mismatched_question_or_rule_before_creating_job(self):
        content = {
            "definition": "r2-custom-paper",
            "definition_version": "paper-v1",
            "task_version": "task-a",
            "question_version_id": "A",
            "grading_ref": "rule-a",
        }
        for field in content:
            with self.subTest(field=field), self.assertRaises(HTTPException) as error:
                create_job(
                    {**content, field: "other"},
                    {"content": content, "receipt": {}},
                    None,
                )
            self.assertEqual(error.exception.status_code, 409)


@unittest.skipUnless(
    os.environ.get("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1",
    "requires isolated migrated PostgreSQL",
)
class ExaminerPaperTests(unittest.TestCase):
    def setUp(self):
        factory = get_session_factory()
        self.flow = ExamFlowService(
            PostgresFlowStore(factory), Questions(), Resources()
        )
        self.bank = SampleBank()
        account = {
            "name": "Examiner",
            "password_hash": hash_password("sample-password"),
        }
        app = create_app(
            accounts={"author": account, "other": account},
            entry_store=PostgresEntryStore(factory),
            exam_flow=self.flow,
            agent_enabled=False,
            question_bank=self.bank,
        )
        app.state.examiner_exam_definition = definition()
        self.admin = TestClient(app, headers={"X-VibeEval-Request": "1"})
        self.candidate = TestClient(app, headers={"X-VibeEval-Request": "1"})
        self.addCleanup(self.admin.close)
        self.addCleanup(self.candidate.close)
        self.enterContext(patch.dict(os.environ, {"VIBEEVAL_ROOM_TOKEN_KEY": "x" * 64}))
        self.login("author")
        self.path = "/api/v1/admin/r2/rooms"

    def login(self, who):
        self.assertEqual(
            self.admin.post(
                "/api/v1/admin/login",
                json={"username": who, "password": "sample-password"},
            ).status_code,
            200,
        )

    def payload(self, *versions, same=True):
        return {
            "candidate_name": "联调考生",
            "admission_expires_at": int(time.time()) + 3600,
            "request_key": uuid4().hex,
            "paper": {
                "same_repository_only": same,
                "items": [{"question_version_id": v} for v in versions],
            },
        }

    def test_unclaimed_room_becomes_blank_at_cutoff(self):
        body = self.payload("B", "A")
        response = self.admin.post(self.path, json=body)
        self.assertEqual(response.status_code, 200)
        room_id = response.json()["room"]["id"]
        with patch(
            "app.admin.rooms.time.time", return_value=body["admission_expires_at"]
        ):
            result = self.admin.get(f"{self.path}/{room_id}").json()
            self.assertEqual(result["exam_status"], "blank")
            self.assertFalse(result["token_available"])
            self.assertEqual(
                [s["title"] for s in result["stages"]], ["业务拓展 B", "业务拓展 A"]
            )
            self.assertTrue(all(s["receipt"] is None for s in result["stages"]))
            rooms = self.admin.get(self.path, params={"status": "blank"}).json()
            self.assertIn(room_id, [room["id"] for room in rooms["items"]])
            self.assertEqual(
                self.admin.post(f"{self.path}/{room_id}/token").status_code, 410
            )
            self.login("other")
            self.assertEqual(self.admin.get(f"{self.path}/{room_id}").status_code, 404)

    def test_selection_rules(self):
        for versions, same, status in [
            (("B",), True, 200),
            (("A", "C"), True, 422),
            (("A", "C"), False, 200),
            (("preparing",), True, 409),
            (("missing",), True, 404),
            ((), True, 422),
            (("A",) * 17, True, 422),
        ]:
            with self.subTest(versions=versions, same=same):
                self.assertEqual(
                    self.admin.post(
                        self.path, json=self.payload(*versions, same=same)
                    ).status_code,
                    status,
                )
        body = self.payload("A")
        self.assertEqual(
            self.admin.post(
                self.path,
                json={
                    **body,
                    "template_version": "a" * 64,
                },
            ).status_code,
            422,
        )
        del body["paper"]["same_repository_only"]
        self.assertEqual(self.admin.post(self.path, json=body).status_code, 422)
        self.login("other")
        self.assertEqual(
            self.admin.post(self.path, json=self.payload("A")).status_code, 404
        )

    def test_order_is_pinned_across_admission_recovery_and_submission(self):
        body = self.payload("B", "A")
        response = self.admin.post(self.path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        created = response.json()
        changed = {**body, "paper": self.payload("A", "B")["paper"]}
        self.assertEqual(self.admin.post(self.path, json=changed).status_code, 409)
        self.bank.stages.clear()
        self.assertEqual(self.admin.post(self.path, json=body).json(), created)

        self.candidate.get("/api/v1/sessions/current")
        admission = self.candidate.post(
            "/api/v1/sessions/verify-token", json={"token": created["token"]}
        ).json()
        sid = admission["session_id"]
        self.assertEqual(admission["workspace_mode"], "r2")
        self.assertEqual(
            self.candidate.get("/api/v1/sessions/current").json()["workspace_mode"],
            "r2",
        )
        self.assertEqual(
            self.candidate.get(f"/api/v1/sessions/{sid}/status").status_code, 409
        )
        exchange = f"/api/v1/sessions/{sid}/exam-access"
        current = "/api/v2/attempts/current"
        view = self.candidate.post(exchange).json()
        self.assertEqual(
            [s["title"] for s in view["stages"]], ["业务拓展 B", "业务拓展 A"]
        )
        self.assertEqual([s["kind"] for s in view["stages"]], ["feature_extension"] * 2)
        self.assertNotIn("private-rule", str(view))
        ids = [s["id"] for s in view["stages"]]
        self.assertEqual(len(set(ids)), 2)

        def command(path):
            version = self.candidate.get(current).json()["state_version"]
            result = self.candidate.post(
                "/api/v2/" + path,
                json={"request_key": uuid4().hex, "expected_state_version": version},
            )
            self.assertEqual(result.status_code, 200, result.text)
            return result.json()

        command(f"attempts/{view['attempt_id']}/prepare")
        workspaces, receipts = [], []
        for stage_id, key in zip(ids, ("B", "A"), strict=True):
            started = command(f"stages/{stage_id}/start")
            self.assertEqual(started["current_stage"]["id"], stage_id)
            workspaces.append(started["current_stage"]["workspace_id"])
            draft = f"/api/v2/stages/{stage_id}/summary"
            self.assertIsNone(self.candidate.get(draft).json()["value"])
            self.assertEqual(
                self.candidate.put(
                    draft, json={"expected_revision": 0, "text": key}
                ).status_code,
                200,
            )
            self.assertEqual(
                self.candidate.post(exchange).json()["current_stage"]["id"], stage_id
            )
            self.assertEqual(self.candidate.get(draft).json()["value"], key)
            receipt = command(f"stages/{stage_id}/submit")
            receipts.append(receipt["id"])
            self.assertEqual(receipt["stage_id"], stage_id)
            sealed = self.flow.export_submission(sid, stage_id)["content"]
            self.assertEqual(sealed["question_version_id"], key)
            self.assertEqual(sealed["grading_ref"], f"private-rule-{key}")
            self.assertEqual(sealed["summary"]["value"], key)
        self.assertEqual(len(set(workspaces)), 2)
        self.assertEqual(len(set(receipts)), 2)
        room = self.admin.get(self.path + "/" + created["room"]["id"]).json()
        self.assertEqual(room["exam_status"], "completed")
        self.assertEqual([s["receipt"]["id"] for s in room["stages"]], receipts)
