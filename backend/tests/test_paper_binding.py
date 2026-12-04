"""Run the Datasette import adapter against PostgreSQL and the normal room/marking APIs."""

import hashlib
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi import HTTPException
from fastapi.testclient import TestClient
from manual.build_datasette_grading_bundle import TASKS as GRADING_TASKS
from manual.build_datasette_grading_bundle import build
from stage_resource_support import IMAGE, Model, Sandbox

from app.admin.accounts import hash_password
from app.admin.paper_binding import (
    DatasetteImport,
    PaperBindingError,
    bind_datasette_version,
    resolve_bound_versions,
)
from app.admin.stage_evaluation import rule_for
from app.db.models import PaperVersionBinding
from app.db.session import get_session_factory
from app.exam_flow import ExamFlowService, PostgresFlowStore
from app.exams.postgres import PostgresEntryStore
from app.llm.config import LLMSettings
from app.main import create_app
from app.stage_resources import StageResources
from app.stage_resources.sandbox import StageSandboxAdapter
from app.submissions.storage import SnapshotStore
from examples.datasette_exam import TASKS
from examples.r2_exam import INTERVIEW_DRAFT, assemble


class ImageChecks(unittest.TestCase):
    def test_requires_exact_image_and_runsc(self):
        client = Mock()
        adapter = StageSandboxAdapter(client, "test")
        client.images.get.return_value.id = IMAGE
        client.info.return_value = {"Runtimes": {"runsc": {}}}
        self.assertTrue(adapter.check_paper_image(IMAGE))
        client.images.get.return_value.id = "another"
        self.assertFalse(adapter.check_paper_image(IMAGE))
        client.images.get.return_value.id = IMAGE
        client.info.return_value = {"Runtimes": {}}
        self.assertFalse(adapter.check_paper_image(IMAGE))


@unittest.skipUnless(
    os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") == "1", "requires isolated PostgreSQL"
)
class BindingTests(unittest.TestCase):
    def setUp(self):
        self.factory = get_session_factory()
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        public = Path(__file__).resolve().parents[2] / "problems/datasette-r2"
        private = root / "private"
        private.mkdir()
        self.bundle = root / "grading"
        writable = ("datasette/views/table.py", "tests/test_candidate.py")
        images = {}
        for key, _, _ in TASKS:
            src = public / key
            workspace = root / key / "workspace"
            files = {
                "README.md": (src / "README.md").read_text(encoding="utf-8"),
                "tests/test_public.py": (src / "test_public.py").read_text(
                    encoding="utf-8"
                ),
                **dict.fromkeys(writable, "# baseline\n"),
            }
            for path, content in files.items():
                target = workspace / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.encode())
            (workspace.parent / "manifest.json").write_text(
                json.dumps(
                    {
                        "task_version": key + "-fixture",
                        "files": list(files),
                        "writable": writable,
                        "file_sha256": {
                            "README.md": hashlib.sha256(
                                files["README.md"].encode()
                            ).hexdigest()
                        },
                    }
                ),
                encoding="utf-8",
            )
            grading = GRADING_TASKS[key]
            private_source = f"# private fixture\nimport unittest\nclass {grading['private_class']}(unittest.TestCase):\n"
            for _, _, method, _ in grading["private"]:
                private_source += f"    def {method}(self): pass\n"
            (private / ("test_" + key.replace("-", "_") + ".py")).write_bytes(
                private_source.encode()
            )
            images[key] = IMAGE
            if key == "column-statistics":
                self.files = files
        build(root, private, self.bundle, images)
        images.update({"tinydb-understanding": IMAGE, "tinydb-review": IMAGE})
        provider, specs, self.exam = assemble(root, images, INTERVIEW_DRAFT)
        self.sandbox = Sandbox()
        self.sandbox.check_paper_image = Mock(return_value=True)
        self.resources = StageResources(
            self.factory,
            specs,
            self.sandbox,
            snapshots=SnapshotStore(root / "snapshots"),
            settings=LLMSettings("https://fixture.invalid", "fixture", "fixture"),
            client=Model(),
        )
        self.flow = ExamFlowService(
            PostgresFlowStore(self.factory), provider, self.resources
        )
        self.app = create_app(
            accounts={
                "author": {"name": "Author", "password_hash": hash_password("fixture")}
            },
            entry_store=PostgresEntryStore(self.factory),
            exam_flow=self.flow,
            agent_enabled=False,
        )
        self.app.state.datasette_definition = self.exam
        self.source = {"repository_id": "datasette", "source_commit": "a" * 40}
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "VIBEEVAL_DATASETTE_PAPER_SOURCES": json.dumps(
                        {"column-statistics-fixture": self.source}
                    ),
                    "VIBEEVAL_DATASETTE_GRADING_BUNDLE": str(self.bundle),
                    "VIBEEVAL_ROOM_TOKEN_KEY": "x" * 64,
                },
            )
        )
        self.data = DatasetteImport(
            question_version_id="binding-" + uuid4().hex,
            kind="feature_extension",
            title="补齐列统计",
            **self.source,
            task_text=self.files["README.md"],
            interview=json.loads(INTERVIEW_DRAFT.read_bytes())["column-statistics"],
            files=tuple(self.files),
            writable=writable,
            public_test_sha256=hashlib.sha256(
                self.files["tests/test_public.py"].encode()
            ).hexdigest(),
            grading_profile="column-statistics-70-30-v2",
        )

    def bind(self, data=None):
        with self.factory.begin() as db:
            return bind_datasette_version(db, self.app, data or self.data)

    def test_rejects_mismatches_and_rolls_back_with_import(self):
        for field, value in [
            ("source_commit", "b" * 40),
            ("repository_id", "other"),
            ("task_text", "other"),
            ("interview", ("wrong", "order")),
            ("files", ("missing",)),
            ("writable", ("README.md",)),
            ("public_test_sha256", "0" * 64),
            ("grading_profile", "other"),
        ]:
            with (
                self.subTest(field=field),
                self.assertRaises(PaperBindingError) as error,
            ):
                self.bind(self.data.model_copy(update={field: value}))
            self.assertEqual(error.exception.code, "MATERIAL_MISMATCH")
        self.sandbox.check_paper_image.return_value = False
        with self.assertRaises(PaperBindingError) as error:
            self.bind()
        self.assertEqual(error.exception.code, "SANDBOX_UNAVAILABLE")
        self.sandbox.check_paper_image.return_value = True
        with (
            self.assertRaisesRegex(RuntimeError, "cancel import"),
            self.factory.begin() as db,
        ):
            bind_datasette_version(db, self.app, self.data)
            raise RuntimeError("cancel import")
        (self.bundle / "column-statistics-private.py").write_bytes(b"# changed")
        with self.assertRaises(PaperBindingError) as error:
            self.bind()
        self.assertEqual(error.exception.code, "GRADING_UNAVAILABLE")
        # Even a freshly hashed test module must contain the registered test methods.
        manifest = self.bundle / "manifest.json"
        content = json.loads(manifest.read_bytes())
        content["rules"]["column-statistics-fixture"]["modules"][
            "column-statistics-private.py"
        ] = hashlib.sha256(b"# changed").hexdigest()
        manifest.write_text(json.dumps(content), encoding="utf-8")
        with self.assertRaises(PaperBindingError) as error:
            self.bind()
        self.assertEqual(error.exception.code, "GRADING_UNAVAILABLE")
        with self.factory() as db:
            self.assertIsNone(
                db.get(PaperVersionBinding, self.data.question_version_id)
            )

    def test_legacy_authoring_upload_retries_binding_on_same_version(self):
        headers = {"X-VibeEval-Request": "1"}
        admin = self.enterContext(TestClient(self.app, headers=headers))
        self.assertTrue(
            admin.post(
                "/api/v1/admin/login",
                json={"username": "author", "password": "fixture"},
            ).is_success
        )
        root = "/api/v1/admin/r2/authoring"
        task = admin.post(root, json={"request_key": str(uuid4())}).json()["id"]
        document = (
            Path(__file__).resolve().parents[2]
            / "docs/examples/column-statistics-question.md"
        ).read_text(encoding="utf-8")
        manifest = {
            "schema_version": 1,
            "task_id": task,
            "item_key": "column-statistics",
            "title": "Datasette 业务拓展 · 补齐列统计 " + uuid4().hex,
            "repository": "Datasette",
            "kind": "feature_extension",
            "source_version": "sha256:0e4fc9e17bc9e49077183b4a7fb9622fdad3e45718c09a485ce95fbdff084070",
        }
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("QUESTION.md", document)
            archive.writestr("materials/README.md", self.files["README.md"])
            archive.writestr(
                "materials/test_public.py", self.files["tests/test_public.py"]
            )
        upload = f"{root}/{task}/items"

        def submit():
            reply = admin.post(upload, content=output.getvalue())
            self.assertEqual(reply.status_code, 200, reply.text)
            return reply.json()

        pending = submit()
        version = pending["question_version_id"]
        self.assertRegex(version, r"^authq_[a-f0-9]{64}$")
        self.assertEqual(pending["binding_status"], "pending")
        catalogue = "/api/v1/admin/r2/questions?scope=mine&import_status=ready"

        def ready_ids():
            return [
                q["question_version_id"] for q in admin.get(catalogue).json()["items"]
            ]

        self.assertNotIn(version, ready_ids())
        reference = self.data.model_dump(
            include={
                "repository_id",
                "source_commit",
                "files",
                "writable",
                "grading_profile",
            }
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "VIBEEVAL_AUTHORING_DATASETTE_BINDINGS": json.dumps(
                        {version: reference}
                    )
                },
            )
        )
        self.sandbox.check_paper_image.return_value = False
        self.assertIn("SANDBOX_UNAVAILABLE", submit()["message"])
        self.assertNotIn(version, ready_ids())
        self.sandbox.check_paper_image.return_value = True
        ready = submit()
        self.assertEqual(ready["question_version_id"], version)
        self.assertEqual(ready["binding_status"], "ready", ready)
        self.assertIn(version, ready_ids())
        with self.factory() as db:
            self.assertIsNotNone(db.get(PaperVersionBinding, version))
            self.assertEqual(
                self.app.state.question_bank.resolve_versions(db, "other", [version]),
                {},
            )
        response = admin.post(
            "/api/v1/admin/r2/rooms",
            json={
                "candidate_name": "进口版本联调",
                "admission_expires_at": int(time.time()) + 3600,
                "request_key": uuid4().hex,
                "paper": {
                    "same_repository_only": False,
                    "items": [{"question_version_id": version}],
                },
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["room"]["stage_count"], 1)

    def test_concurrent_retries_preserve_version(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.bind, [self.data, self.data]))
        self.assertEqual(results[0], results[1])
        with self.assertRaises(PaperBindingError) as error:
            self.bind(self.data.model_copy(update={"title": "revised"}))
        self.assertEqual(error.exception.code, "VERSION_CONFLICT")
        with self.factory() as db:
            self.assertEqual(resolve_bound_versions(db, ["pending"]), {"pending": None})

    def test_room_uses_archived_workspace_questions_and_marking(self):
        stage = self.bind()
        # Retire the original in-memory release and private grading directory.
        self.resources.specs.clear()
        self.flow.questions.items.clear()
        self.flow.questions.code_questions.items.clear()
        self.bundle.rename(self.bundle.with_name("retired"))
        self.app.state.datasette_definition = None
        self.app.state.question_bank = SimpleNamespace(
            resolve_versions=lambda db, user, ids: resolve_bound_versions(
                db,
                [v for v in ids if user == "author" and v == stage.question_version_id],
            )
        )
        headers = {"X-VibeEval-Request": "1"}
        admin = self.enterContext(TestClient(self.app, headers=headers))
        candidate = self.enterContext(TestClient(self.app, headers=headers))
        admin.post(
            "/api/v1/admin/login", json={"username": "author", "password": "fixture"}
        ).raise_for_status()
        room = admin.post(
            "/api/v1/admin/r2/rooms",
            json={
                "candidate_name": "Fixture",
                "admission_expires_at": int(time.time()) + 3600,
                "request_key": uuid4().hex,
                "paper": {
                    "same_repository_only": True,
                    "items": [{"question_version_id": stage.question_version_id}],
                },
            },
        )
        room.raise_for_status()
        candidate.get("/api/v1/sessions/current")
        admitted = candidate.post(
            "/api/v1/sessions/verify-token", json={"token": room.json()["token"]}
        )
        admitted.raise_for_status()
        session = admitted.json()["session_id"]
        candidate.post(f"/api/v1/sessions/{session}/exam-access").raise_for_status()
        self.enterContext(
            patch.dict("stage_resource_support.FILES", self.files, clear=True)
        )
        state = self.flow.prepare(
            session, self.flow.current(session)["state_version"], "prepare"
        )
        stage_id = state["current_stage"]["id"]
        state = self.flow.start(session, stage_id, state["state_version"], "start")
        phase = state["current_phase"]["id"]
        current = candidate.get("/api/v2/attempts/current").json()
        self.assertEqual(
            current["current_phase"]["public_test_profile"], "datasette_unittest_v1"
        )
        run = f"/api/v2/phases/{phase}/test-run"
        self.assertEqual(
            candidate.post(run, json={"command": "from package"}).status_code, 422
        )
        result = candidate.post(run, json={})
        result.raise_for_status()
        self.assertEqual(
            self.sandbox.calls[-1][2],
            'python -m unittest discover -s tests -p "test_*.py" -v',
        )
        self.assertEqual(
            self.flow.get_questions(session, phase)[0]["body"], self.data.task_text
        )
        self.assertEqual(
            tuple(self.sandbox.calls[0][1].writable_files), self.data.writable
        )
        state = self.flow.finish_phase(session, phase, state["state_version"], "finish")
        phase = state["current_phase"]["id"]
        self.assertIsNone(state["current_phase"]["public_test_profile"])
        self.assertEqual(
            candidate.post(f"/api/v2/phases/{phase}/test-run", json={}).status_code, 403
        )
        questions = self.flow.get_questions(session, phase)
        self.assertEqual(tuple(q["body"] for q in questions), self.data.interview)
        for q in questions:
            self.flow.save_answer(session, phase, q["id"], 0, "答复")
        receipt = self.flow.submit(
            session, stage_id, self.flow.current(session)["state_version"], "submit"
        )
        endpoint = "/api/v1/admin/r2/submissions/" + receipt["id"]
        materials = admin.post(endpoint + "/four-stage/materials")
        materials.raise_for_status()
        meta = materials.json()["metadata"]
        self.assertEqual(meta["question_version_id"], self.data.question_version_id)
        self.assertEqual(
            rule_for(meta, self.resources)["fingerprint"], meta["objective_sha256"]
        )
        self.assertEqual(admin.get(endpoint).json()["objective_max"], 70)
        self.assertNotIn("private fixture", materials.text + str(questions))
        with self.factory() as db:
            row = db.get(PaperVersionBinding, self.data.question_version_id)
            row.objective = {
                **row.objective,
                "sources": {
                    **row.objective["sources"],
                    "column-statistics-private.py": "# substituted",
                },
            }
            db.flush()
            with self.assertRaises(HTTPException) as error:
                rule_for(meta, db=db)
            self.assertEqual(error.exception.status_code, 409)
