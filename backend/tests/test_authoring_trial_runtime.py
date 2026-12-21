"""Opt-in integration with real runsc workspaces and a grading client double.

Use disposable PostgreSQL databases. These tests archive trial submissions
only in VIBEEVAL_TEST_TRIAL_DB. No real LLM request, admission or promotion.
"""

import json
import os
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import docker
from sqlalchemy.orm import sessionmaker
from test_authoring_compiler import COMMIT, FILES, example
from test_authoring_facts import material

from app.admin.authoring_package import read_package
from app.authoring import certificate, compiler, facts, images, trial, verification
from app.authoring.draft import Draft
from app.db.session import create_db_engine
from app.exam_flow.types import digest
from app.grading import four_worker
from app.grading import python_scenarios as scenarios


class FixtureGrader:
    """Stub only the external LLM. The worker parses and checks every reply."""

    def __init__(self, probe):
        self.probe = probe
        self.calls = 0

    async def complete(self, payload):
        self.calls += 1
        ctx = json.loads(payload["messages"][1]["content"])
        if "events" in ctx:
            event = ctx["events"][0]["id"]
            result = dict(
                score=5,
                claims=[
                    dict(text="测试替身引用过程记录", evidence=[{"event_id": event}])
                ],
            )
        else:
            result = dict(
                marks=[self.mark(ctx["answers"], c) for c in ctx["criteria"]],
                review_note="",
            )
        return dict(
            model=payload["model"],
            usage=dict(
                prompt_tokens=90, completion_tokens=25, prompt_cache_hit_tokens=60
            ),
            choices=[
                dict(message=dict(content=json.dumps(result, ensure_ascii=False)))
            ],
        )

    def mark(self, answers, criterion):
        answer = answers[criterion["answer_id"]]
        indexed = isinstance(answer, dict) and "reports" not in answer
        parts = list(
            four_worker.strings(
                answer["reports"]
                if isinstance(answer, dict) and not indexed
                else answer
            )
        )
        text = ("" if indexed else " ").join(parts)
        score = criterion["maximum"]
        if not text.strip():
            score = 0
        elif (
            self.probe
            and criterion["key"] == self.probe["criterion"]
            and self.probe["probe"]["mistake"] in text
        ):
            score = 0
        elif "待查" in text:
            score /= 2
        if indexed:
            return dict(
                key=criterion["key"],
                score=score,
                reason="仅供协议验证的测试替身",
                passage=next(iter(answer), ""),
            )
        return dict(
            key=criterion["key"],
            score=score,
            reason="仅供协议验证的测试替身",
            quote=next((p for p in parts if p.strip()), ""),
            evidence=[],
        )


@unittest.skipUnless(
    os.environ.get("VIBEEVAL_RUN_AUTHORING_TRIAL_TESTS") == "1",
    "Requires a disposable PostgreSQL pair, a local runsc engine and the authoring base image",
)
class TrialRuntimeTests(unittest.TestCase):
    def setUp(self):
        dbname = os.environ["VIBEEVAL_TEST_TRIAL_DB"]
        socket = os.environ["SANDBOX_DOCKER_URL"]
        self.assertTrue(dbname and dbname != os.environ["POSTGRES_DB"])
        self.assertTrue(socket.startswith("unix://"))
        self.docker = docker.DockerClient(base_url=socket, timeout=30)
        self.addCleanup(self.docker.close)
        self.assertIn("runsc", self.docker.info()["Runtimes"])
        self.image = os.environ["VIBEEVAL_AUTHORING_BASE_IMAGE"]
        self.assertRegex(self.image, r"^sha256:[0-9a-f]{64}$")
        snapshots = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                dict(
                    VIBEEVAL_AUTHORING_TRIAL_DATABASE_URL="",
                    VIBEEVAL_AUTHORING_TRIAL_DB=dbname,
                    VIBEEVAL_AUTHORING_TRIAL_SNAPSHOTS=snapshots,
                    SANDBOX_BACKEND_REF="trial-test-gvisor",
                    VIBEEVAL_ROOM_TOKEN_KEY=secrets.token_hex(32),
                    VIBEEVAL_AGENT_ENABLED="1",
                    LLM_BASE_URL="http://127.0.0.1:1/v1",
                    LLM_API_KEY="fixture",
                    LLM_MODEL="fixture",
                ),
            )
        )
        engine = create_db_engine()
        self.addCleanup(engine.dispose)
        self.lease = Mock(factory=sessionmaker(engine, expire_on_commit=False))

    def exercise(self, doc, files, variants, probe):
        writable = list(variants.get("reference", {}))
        image = images.create_image(self.docker, self.image, files, writable)
        compiled = compiler.compile_draft(
            doc,
            "org/project",
            COMMIT,
            images.specification(image, files, writable),
            files,
            control_hashes={
                k: digest(images.files_hash(v)) for k, v in variants.items()
            },
        )
        if doc.coding:
            controls = verification.controls(
                compiled, files, variants, os.environ["SANDBOX_DOCKER_URL"]
            )
            self.assertEqual([r["score"] for r in controls], [10, 35, 70])
        raw = compiler.pack(
            compiled, "author_" + uuid4().hex, "q1", "仅用于隔离工作区协议测试"
        )
        metadata, fingerprint = read_package(raw)
        grader = FixtureGrader(probe)
        with patch.object(four_worker.LLMClient, "complete", grader.complete):
            _, receipt = trial.run(
                self.lease,
                compiled,
                metadata,
                fingerprint,
                files,
                variants.get("reference", {}),
                probe,
            )
        rows = receipt["trials"]
        self.assertEqual(self.lease.reserve.call_count, grader.calls)
        self.assertEqual(self.lease.meter.call_count, grader.calls)
        self.assertEqual(
            {call.kwargs["phase"] for call in self.lease.reserve.call_args_list},
            {"trial", "process"} if doc.coding else {"trial"},
        )
        self.assertTrue(
            all(
                call.kwargs["submission"] in {r["submission_id"] for r in rows}
                for call in self.lease.reserve.call_args_list
            )
        )
        for call in self.lease.meter.call_args_list:
            self.assertEqual(call.args[0]["prompt_cache_hit_tokens"], 60)
        self.assertEqual(receipt["protocol"], certificate.ADMISSION)
        self.assertTrue(all(r["locked"] and r["worker_completed"] for r in rows))
        self.assertEqual(len({r["submission_id"] for r in rows}), len(rows))
        if doc.coding:
            self.assertEqual(grader.calls, 2)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["objective"], 70)
            self.assertEqual(rows[0]["public_tests"], [1, 0])
        else:
            # The legacy five-paper protocol still locks every submission.
            # A completely blank paper is graded locally, without a model.
            self.assertCountEqual([r["sample"] for r in rows], certificate.TEXT_SAMPLES)
            blank = next(r for r in rows if r["sample"] == "blank")
            self.assertTrue(blank["scores"])
            self.assertEqual(set(blank["scores"].values()), {0})
            self.assertFalse(blank["attempts"])
            self.assertEqual(grader.calls, 4)
            self.assertTrue(certificate.distinguished(rows, receipt["contrast"]))

    def text(self, kind):
        doc, _, _, grid, review = material(kind)
        probe = facts.contrast(doc, facts.assessments(doc, grid, review))
        self.exercise(doc, FILES, {}, probe)

    def code(self, kind):
        data = example(kind)
        data["sources"]["src"]["quote"] = "def inc(x):"
        for i, q in enumerate(data["questions"]):
            q["sample"] = f"返回 {i + 1}，输入值在返回前递增一。"
        doc = Draft.model_validate(data)
        path = "maths.py"
        variants = dict(
            partial={path: "def inc(x):\n    return x + 1 if x >= 0 else x\n"},
            reference={path: FILES[path]},
        )
        baseline = {
            **FILES,
            path: "def inc(x):\n    return 1 if x == 0 else x\n",
            scenarios.PUBLIC_PATH: scenarios.public_script(doc.tests),
        }
        self.exercise(doc, baseline, variants, None)

    def test_reading_trial(self):
        self.text("repository_understanding")

    def test_review_trial(self):
        self.text("code_review")

    def test_extension_trial(self):
        self.code("feature_extension")

    def test_bug_fix_trial(self):
        self.code("bug_fix")
