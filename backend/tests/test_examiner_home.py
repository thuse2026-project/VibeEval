"""Dashboard counts and drill-down use one owner-scoped PostgreSQL view.

Only status fixtures are inserted below. They are not deployment/trial evidence.
"""

import os
import time
import unittest
from copy import deepcopy
from uuid import uuid4

import test_paper_binding as integration
from fastapi.testclient import TestClient

from app.db.models import (
    ExamFlowAttempt,
    ExamGradePublication,
    ExaminerRoom,
    Invitation,
    StageGradingJob,
)

ROOT = "/api/v1/admin/r2"


@unittest.skipUnless(
    os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1", "requires isolated PostgreSQL"
)
class HomeTests(unittest.TestCase):
    def setUp(self):
        case = integration.BindingTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.owner = "dash_" + uuid4().hex[:12]
        accounts = case.app.state.auth.accounts
        for name in (self.owner, self.owner + "_peer"):
            accounts[name] = dict(accounts["author"])
        self.client = case.admin_client(self.owner)
        self.other = case.admin_client(self.owner + "_peer")

    def read(self, client=None):
        response = (client or self.client).get(ROOT + "/home").raise_for_status()
        self.assertIn("no-store", response.headers["cache-control"])
        return response.json()

    def create_room(self, client=None):
        client = client or self.client
        template = self.read(client)["meta"]["current_template"]
        return (
            client.post(
                ROOT + "/rooms",
                json=dict(
                    template_version=template["version"],
                    candidate_name="同名考生",
                    admission_expires_at=int(time.time()) + 3000,
                    request_key=uuid4().hex,
                ),
            )
            .raise_for_status()
            .json()
        )

    def set_exam_state(self, kind):
        created = self.create_room()
        _, sid = self.case.enter_room(created)
        room = created["room"]["id"]
        if kind == "admitted":
            return room, None
        with self.case.factory.begin() as db:
            attempt = db.get(ExamFlowAttempt, sid)
            state = deepcopy(attempt.state_json)
            state["status"] = "running" if kind == "running" else "completed"
            rows = []
            for index, stage in enumerate(state["stages"]):
                receipt = "submission_" + uuid4().hex
                stage["receipt"] = {"id": receipt, "content_sha256": "a" * 64}
                components = {
                    "answers": {
                        "status": (
                            "needs_review"
                            if kind == "review" and index == 1
                            else "pending"
                        )
                    }
                }
                if kind == "graded":
                    components["examiner_review"] = {
                        "final": 0,
                        "policy": "fixed-answers-process-v1",
                    }
                db.add(
                    StageGradingJob(
                        submission_id=receipt,
                        created_at=int(time.time()),
                        basis={},
                        components=components,
                    )
                )
                rows.append({"submission_id": receipt, "score": 0})
            if kind == "missing":
                state["stages"][-1]["receipt"] = None
            if kind == "published":
                db.add(
                    ExamGradePublication(
                        session_id=sid, record={"stages": rows, "total": 0}
                    )
                )
            attempt.state_json = state
            return room, rows[1]["submission_id"]

    def test_all_pages_keep_status_order_and_match_summary(self):
        self.assertEqual(TestClient(self.case.app).get(ROOT + "/home").status_code, 401)
        foreign = self.create_room(self.other)
        target, target_submission = self.set_exam_state("review")
        self.set_exam_state("published")
        self.set_exam_state("graded")
        self.set_exam_state("pending")
        self.set_exam_state("missing")
        self.set_exam_state("running")
        self.set_exam_state("admitted")
        now = int(time.time())
        with self.case.factory.begin() as db:
            # A review older than the first 100 same-name admissions must still be counted.
            for i in range(104):
                rid = "room_" + uuid4().hex
                token = uuid4().hex + uuid4().hex
                db.add(
                    Invitation(
                        token_hash=token,
                        candidate_id=rid,
                        candidate_name="同名考生",
                        exam_id=rid,
                        exam_title="跨页",
                        duration_minutes=60,
                        expires_at=now - 10 if i == 0 else now + 1000,
                    )
                )
                db.flush()
                db.add(
                    ExaminerRoom(
                        room_id=rid,
                        creator=self.owner,
                        invitation_hash=token,
                        request_key=uuid4().hex,
                        created_at=now + i,
                        definition=self.case.exam.model_dump(mode="json"),
                    )
                )
        data = self.read()
        self.assertEqual(
            data["counts"],
            dict(
                invited=103,
                expired=1,
                admitted=1,
                in_progress=2,
                completed=4,
                needs_review=1,
                awaiting_grade=1,
                awaiting_publish=1,
                published=1,
            ),
        )
        self.assertEqual(len(data["recent"]), 5)
        self.assertEqual(
            [r["action"] for r in data["todos"]],
            ["needs_review", "awaiting_grade", "awaiting_publish"],
        )
        self.assertEqual(data["todos"][0]["id"], target)
        self.assertEqual(
            data["todos"][0]["grading"]["review_submission_id"], target_submission
        )
        self.assertNotIn("tok_", str(data))
        self.assertNotIn("components", str(data))
        for key, total in data["counts"].items():
            ids = []
            cursor = ""
            while True:
                page = (
                    self.client.get(
                        ROOT + "/rooms",
                        params={
                            "status": key,
                            "cursor": cursor,
                            "limit": 13,
                            "q": "同名",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                ids.extend(i["id"] for i in page["items"])
                cursor = page["next_cursor"]
                if cursor is None:
                    break
                self.assertLessEqual(len(ids), total)
            self.assertEqual(len(set(ids)), total, key)
            self.assertEqual(len(ids), total, key)
            self.assertNotIn(foreign["room"]["id"], ids)
        self.assertEqual(
            self.client.get(
                ROOT + "/rooms", params={"cursor": foreign["room"]["id"]}
            ).status_code,
            422,
        )
        self.assertEqual(self.read(self.other)["counts"]["invited"], 1)

    def test_empty_and_local_tasks_are_account_scoped(self):
        data = self.read()
        self.assertFalse(any(data["counts"].values()))
        self.assertEqual(data["todos"], [])
        task = (
            self.client.post(ROOT + "/authoring", json={"request_key": uuid4().hex})
            .raise_for_status()
            .json()
        )
        item = self.read()["tasks"][0]
        self.assertEqual(
            (item["task_id"], item["status"]), (task["id"], "waiting_upload")
        )
        self.assertEqual(self.read(self.other)["tasks"], [])
