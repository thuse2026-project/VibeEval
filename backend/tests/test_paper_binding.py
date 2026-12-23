"""Run the Datasette import adapter against PostgreSQL and the normal room/marking APIs."""

import hashlib
import json
import os
import tempfile
import time
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi import HTTPException
from fastapi.testclient import TestClient
from manual.build_datasette_grading_bundle import TASKS as GRADING_TASKS
from manual.build_datasette_grading_bundle import build
from stage_resource_support import IMAGE, Model, Sandbox, completion
from test_question_authoring import document

from app.admin.accounts import hash_password
from app.admin.paper_binding import (
    DatasetteImport,
    PaperBindingError,
    bind_datasette_version,
    resolve_bound_versions,
)
from app.admin.stage_evaluation import rule_for
from app.db.models import (
    AuthoringItem,
    ExamGradePublication,
    PaperVersionBinding,
    StageGradingJob,
)
from app.db.session import get_session_factory
from app.exam_flow import ExamFlowService, PostgresFlowStore
from app.exams.postgres import PostgresEntryStore
from app.grading.datasette import trusted_tests
from app.llm.config import LLMSettings
from app.main import create_app
from app.sandbox.runtime import SandboxOperationFailed
from app.stage_resources import StageResources
from app.stage_resources.sandbox import StageSandboxAdapter, StageSandboxRuntime
from app.submissions.storage import SnapshotStore
from examples import r2_exam, r2_marking_worker
from examples.datasette_exam import TASKS
from examples.r2_exam import INTERVIEW_DRAFT, assemble


class ImageChecks(unittest.TestCase):
    @patch("app.stage_resources.sandbox.docker.DockerClient")
    def test_metadata_probe_recovers_without_caching_failures(self, connect):
        runtime = StageSandboxRuntime(backend_ref="fixture")
        client = connect.return_value
        client.info.side_effect = [TimeoutError(), {"Runtimes": {"runsc": {}}}]
        client.images.get.return_value.id = IMAGE
        with self.assertRaises(SandboxOperationFailed):
            runtime.check_paper_images([IMAGE])
        self.assertTrue(runtime.check_paper_image(IMAGE))
        self.assertEqual(client.close.call_count, 2)

    def test_requires_exact_image_and_runsc(self):
        client = Mock()
        adapter = StageSandboxAdapter(client, "test")
        client.images.get.return_value.id = IMAGE
        client.info.return_value = {"Runtimes": {"runsc": {}}}
        self.assertTrue(adapter.check_paper_image(IMAGE))
        self.assertEqual(adapter.check_paper_images([IMAGE]), [IMAGE])
        client.images.get.return_value.id = "another"
        self.assertFalse(adapter.check_paper_image(IMAGE))
        client.images.get.return_value.id = IMAGE
        client.info.return_value = {"Runtimes": {}}
        self.assertEqual(adapter.check_paper_images([IMAGE]), [])
        self.assertFalse(adapter.check_paper_image(IMAGE))


class FacetResponses:
    """Return controlled second-page results to the published test cases."""

    def __init__(self, failed):
        self.failed = failed

    def call(self, operation, identity, **args):
        if operation in {"create", "close"}:
            return None
        if operation != "get":
            raise AssertionError(operation)
        if "_next" not in args["path"]:
            contents = {"next_url": "http://localhost/data/items.json?_next=2"}
        else:
            buckets = []
            for value, count in (("A", 2), ("B", 1), ("C", 1)):
                url = f"/data/items?category={value}&_size=2"
                if self.failed == "links":
                    url += "&_next=2"
                buckets.append(
                    {
                        "value": value,
                        "count": 1 if self.failed == "counts" else count,
                        "toggle_url": url,
                        "selected": False,
                    }
                )
            contents = {
                "facet_results": {"results": {"category": {"results": buckets}}}
            }
        return {"status_code": 200, "text": json.dumps(contents)}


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
        sources = {}
        self.imports, self.release_files = {}, {}
        interview = json.loads(INTERVIEW_DRAFT.read_bytes())
        images = {}
        for key, title, _ in TASKS:
            writable = ("datasette/views/table.py", "tests/test_candidate.py")
            if key == "facet-pagination":
                writable += ("datasette/facets.py", "datasette/views/table_extras.py")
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
            images[key] = "sha256:" + "b" * 64 if key == "facet-pagination" else IMAGE
            source = {
                "repository_id": "datasette",
                "source_commit": ("b" if key == "facet-pagination" else "a") * 40,
            }
            sources[key + "-fixture"] = source
            self.release_files[key] = files
            self.imports[key] = DatasetteImport(
                question_version_id="binding-" + uuid4().hex,
                kind="bug_fix" if key == "facet-pagination" else "feature_extension",
                title=title,
                **source,
                task_text=files["README.md"],
                interview=interview[key],
                files=tuple(files),
                writable=writable,
                public_test_sha256=hashlib.sha256(
                    files["tests/test_public.py"].encode()
                ).hexdigest(),
                grading_profile=key + "-70-30-v2",
            )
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
        password_hash = hash_password("fixture")
        self.app = create_app(
            accounts={
                name: {"name": name.title(), "password_hash": password_hash}
                for name in ("author", "other")
            },
            entry_store=PostgresEntryStore(self.factory),
            exam_flow=self.flow,
            agent_enabled=False,
        )
        self.app.state.datasette_definition = self.exam
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "VIBEEVAL_DATASETTE_PAPER_SOURCES": json.dumps(sources),
                    "VIBEEVAL_DATASETTE_GRADING_BUNDLE": str(self.bundle),
                    "VIBEEVAL_ROOM_TOKEN_KEY": "x" * 64,
                },
            )
        )
        self.data = self.imports["column-statistics"]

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
        self.check_authoring_retry("column-statistics")

    def test_facet_authoring_upload_retries_binding_on_same_version(self):
        self.check_authoring_retry("facet-pagination")

    def test_fixed_catalogue_is_public_but_cannot_supply_a_custom_stage(self):
        from app.admin.authoring_bank import FixedPaperCatalogue

        bank = self.app.state.imported_question_bank
        bank.base = FixedPaperCatalogue.from_exam(self.exam, self.resources.specs)
        admin = self.enterContext(
            TestClient(self.app, headers={"X-VibeEval-Request": "1"})
        )
        admin.post(
            "/api/v1/admin/login", json={"username": "author", "password": "fixture"}
        ).raise_for_status()
        root = "/api/v1/admin/r2/questions"
        items = admin.get(root + "?scope=public").json()["items"]
        self.assertEqual(len(items), 40)
        self.assertEqual(len({q["question_id"] for q in items}), 40)
        self.assertEqual(
            Counter(q["kind"] for q in items),
            {
                "repository_understanding": 10,
                "code_review": 10,
                "feature_extension": 10,
                "bug_fix": 10,
            },
        )
        versions = {q["question_version_id"] for q in items}
        self.assertEqual(len(versions), 40)
        for item in items:
            preview = item["question_version_id"] in bank.base.previews
            self.assertEqual(
                item["import_status"], "validating" if preview else "fixed_only"
            )
            detail = admin.get(
                f"{root}/{item['question_id']}/versions/{item['question_version_id']}"
            ).json()
            if preview:
                self.assertEqual(len(detail.pop("phases")), 2)
                self.assertEqual(len(detail.pop("questions")), 1)
            self.assertEqual(detail, item)
        self.assertFalse(
            admin.get(root + "?scope=public&import_status=ready").json()["items"]
        )
        mine = admin.get(root + "?scope=mine").json()["items"]
        self.assertTrue(versions.isdisjoint(q["question_version_id"] for q in mine))
        with self.factory() as db:
            self.assertEqual(
                bank.resolve_versions(db, "author", versions), dict.fromkeys(versions)
            )

    def test_public_release_uses_verified_snapshot_without_git_mapping(self):
        from app.admin.authoring_bank import FixedPaperCatalogue

        catalogue = FixedPaperCatalogue.from_exam(self.exam, self.resources.specs)
        with patch.dict(os.environ, {"VIBEEVAL_DATASETTE_PAPER_SOURCES": "{}"}):
            catalogue.bind_published_code(self.app)
            catalogue.bind_published_code(self.app)
        with self.factory() as db:
            items = catalogue.list_versions(db, "other", "public")
            ready = [item for item in items if item["import_status"] == "ready"]
            self.assertEqual(len(ready), 2, items)
            for item in ready:
                self.assertRegex(item["source_commit"], r"^sha256:[0-9a-f]{64}$")
                version = item["question_version_id"]
                stage = catalogue.resolve_versions(db, "other", [version])[version]
                self.assertEqual(stage.key, item["question_id"])

    def test_snapshot_alias_requires_exact_version_and_repository(self):
        from app.admin.authoring_binding import bind_import
        from app.admin.authoring_package import question_version_id, read_package
        from app.admin.paper_binding import bind_release

        sample = self.data
        with self.factory.begin() as db:
            stage = bind_release(db, self.app, sample.kind)
        reference = sample.model_dump(
            include={"repository_id", "files", "writable", "grading_profile"}
        )
        reference["source_commit"] = stage.source_commit
        legacy = "sha256:" + "0" * 64

        def package(source, repository="Datasette", embedded=False):
            buffer = BytesIO()
            files = self.release_files["column-statistics"]
            with ZipFile(buffer, "w") as archive:
                archive.writestr(
                    "manifest.json",
                    json.dumps(
                        dict(
                            schema_version=1,
                            task_id="author_" + uuid4().hex,
                            item_key="renamed",
                            kind=sample.kind,
                            title=sample.title,
                            repository=repository,
                            source_version=source,
                        )
                    ),
                )
                archive.writestr(
                    "QUESTION.md",
                    (
                        Path(__file__).resolve().parents[2]
                        / "docs/examples/column-statistics-question.md"
                    ).read_bytes(),
                )
                archive.writestr("materials/README.md", files["README.md"])
                archive.writestr(
                    "materials/test_public.py", files["tests/test_public.py"]
                )
                if embedded:
                    archive.writestr(
                        "materials/datasette-binding.json", json.dumps(reference)
                    )
            data = buffer.getvalue()
            return (*read_package(data), data)

        old = package(legacy)
        version = question_version_id(old[1])
        with (
            patch.dict(
                os.environ,
                {
                    "VIBEEVAL_R2_RELEASE": "fixture",
                    "VIBEEVAL_AUTHORING_DATASETTE_BINDINGS": "{}",
                },
            ),
            self.factory() as db,
        ):
            with self.assertRaises(PaperBindingError):
                bind_import(db, self.app, *old)
            with self.assertRaises(PaperBindingError):
                bind_import(db, self.app, *package(stage.source_commit, "other", True))
            exact = bind_import(db, self.app, *package(stage.source_commit))
            self.assertEqual(exact.source_commit, stage.source_commit)
            os.environ["VIBEEVAL_AUTHORING_DATASETTE_BINDINGS"] = json.dumps(
                {version: reference}
            )
            self.assertEqual(
                bind_import(db, self.app, *old).question_version_id, version
            )
            with self.assertRaises(PaperBindingError):
                bind_import(db, self.app, *package("sha256:" + "1" * 64))

    def check_authoring_retry(self, stage_key):
        sample = self.imports[stage_key]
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
        if stage_key == "column-statistics":
            body = (
                Path(__file__).resolve().parents[2]
                / "docs/examples/column-statistics-question.md"
            ).read_text(encoding="utf-8")
        else:
            questions = "\n".join(
                f"- Q{i} {body}" for i, body in enumerate(sample.interview, 1)
            )
            body = document("bug_fix").replace(
                "## 阶段二公开材料\n", f"## 阶段二公开材料\n{questions}\n"
            )
        manifest = {
            "schema_version": 1,
            "task_id": task,
            "item_key": stage_key,
            "title": sample.title + " " + uuid4().hex,
            "repository": "Datasette",
            "kind": sample.kind,
            "source_version": "sha256:"
            + hashlib.sha256(stage_key.encode()).hexdigest(),
        }
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.writestr("QUESTION.md", body)
            files = self.release_files[stage_key]
            archive.writestr("materials/README.md", files["README.md"])
            archive.writestr("materials/test_public.py", files["tests/test_public.py"])
        upload = f"{root}/{task}/items"

        def submit():
            reply = admin.post(upload, content=output.getvalue())
            self.assertEqual(reply.status_code, 200, reply.text)
            return reply.json()

        pending = submit()
        version = pending["question_version_id"]
        self.assertRegex(version, r"^authq_[a-f0-9]{64}$")
        self.assertEqual(pending["binding_status"], "pending")
        detail_path = f"/api/v1/admin/r2/questions/{stage_key}/versions/{version}"
        detail = admin.get(detail_path)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["import_status"], "validating")
        self.assertNotIn("questions", detail.json())
        catalogue = "/api/v1/admin/r2/questions?scope=mine&import_status=ready"

        def ready_ids():
            return [
                q["question_version_id"] for q in admin.get(catalogue).json()["items"]
            ]

        self.assertNotIn(version, ready_ids())
        reference = sample.model_dump(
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
        detail = admin.get(detail_path)
        self.assertEqual(detail.status_code, 200, detail.text)
        preview = detail.json()
        self.assertEqual(preview["import_status"], "ready")
        self.assertEqual(preview["question_version_id"], version)
        self.assertEqual(preview["questions"][0]["body"], sample.task_text)
        self.assertTrue(preview["phases"])
        self.assertEqual(
            preview["resources"],
            {
                "files": len(sample.files),
                "writable": list(sample.writable),
                "answers": 20,
                "process": 10,
                "objective": 70,
            },
        )
        for hidden in (
            "grading_ref",
            "private fixture",
            "resource_ref",
            "marking",
            "image_ref",
        ):
            self.assertNotIn(hidden, detail.text)
        # One task may still be waiting for resources even though another
        # import of exactly the same content has already been bound.
        duplicate = admin.post(root, json={"request_key": str(uuid4())}).json()["id"]
        clone = BytesIO()
        with ZipFile(output) as original, ZipFile(clone, "w") as archive:
            for name in original.namelist():
                entry = (
                    json.dumps({**manifest, "task_id": duplicate})
                    if name == "manifest.json"
                    else original.read(name)
                )
                archive.writestr(name, entry)
        with patch.dict(os.environ, {"VIBEEVAL_AUTHORING_DATASETTE_BINDINGS": "{}"}):
            repeated = admin.post(f"{root}/{duplicate}/items", content=clone.getvalue())
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["binding_status"], "pending")
        self.assertEqual(repeated.json()["question_version_id"], version)
        with self.factory.begin() as db:
            db.get(AuthoringItem, (duplicate, stage_key)).updated_at += 10
        self.assertEqual(ready_ids().count(version), 1)
        self.assertEqual(admin.get(detail_path).json(), preview)

        wrong_pair = detail_path.replace("/" + stage_key + "/", "/unknown/")
        self.assertEqual(admin.get(wrong_pair).status_code, 404)
        with self.factory() as db:
            self.assertIsNotNone(db.get(PaperVersionBinding, version))
            self.assertEqual(
                self.app.state.question_bank.resolve_versions(db, "other", [version]),
                {},
            )
        room = {
            "candidate_name": "进口版本联调",
            "admission_expires_at": int(time.time()) + 3600,
            "request_key": uuid4().hex,
            "paper": {
                "same_repository_only": False,
                "items": [{"question_version_id": version}],
            },
        }
        other = self.admin_client("other")
        self.assertEqual(other.get(detail_path).status_code, 404)
        listing = other.get(catalogue)
        listing.raise_for_status()
        self.assertNotIn(
            version, [q["question_version_id"] for q in listing.json()["items"]]
        )
        endpoint = "/api/v1/admin/r2/rooms"
        denied = other.post(endpoint, json=room)
        self.assertEqual(denied.status_code, 404, denied.text)
        for field, label in (
            ("marking", "评分材料"),
            ("objective", "客观评分材料"),
            ("questions", "公开材料"),
            ("spec", "工作区配置"),
        ):
            with self.subTest(field=field):
                with self.factory.begin() as db:
                    binding = db.get(PaperVersionBinding, version)
                    original = getattr(binding, field)
                    setattr(binding, field, {})
                self.assertNotIn(version, ready_ids())
                self.assertFalse(
                    admin.get(f"{root}/{task}").json()["items"][0]["selectable"]
                )
                mismatch = admin.post(endpoint, json=room)
                self.assertEqual(mismatch.status_code, 409, mismatch.text)
                self.assertIn(f"第 1 题的{label}", mismatch.json()["detail"])
                self.assertEqual(admin.get(detail_path).status_code, 409)
                self.assertEqual(other.get(detail_path).status_code, 404)
                with self.factory.begin() as db:
                    setattr(db.get(PaperVersionBinding, version), field, original)
        # A bad binding must not break the whole catalogue or issue a credential.
        with self.factory() as db:
            stage = db.get(PaperVersionBinding, version).stage
        replacements = {
            "missing_fields": {},
            "wrong_version": {**stage, "question_version_id": "another-version"},
            "unbound": {**stage, "resource_ref": "unbound"},
            "wrong_task": {**stage, "task_version": "different-task"},
        }
        for case, replacement in replacements.items():
            with self.subTest(damage=case):
                try:
                    with self.factory.begin() as db:
                        db.get(PaperVersionBinding, version).stage = replacement
                    if case != "wrong_task":
                        self.assertNotIn(version, ready_ids())
                        task_item = admin.get(f"{root}/{task}").json()["items"][0]
                        home_item = next(
                            item
                            for item in admin.get(root).json()["questions"]
                            if item["task_id"] == task
                        )
                        for item in (task_item, home_item, submit()):
                            self.assertFalse(item["selectable"])
                            self.assertEqual(item["status"], "imported")
                            self.assertEqual(item["binding_status"], "failed")
                            self.assertIn("归档", item["message"])
                        duplicate_retry = admin.post(
                            f"{root}/{duplicate}/items", content=clone.getvalue()
                        )
                        self.assertEqual(duplicate_retry.status_code, 200)
                        self.assertFalse(duplicate_retry.json()["selectable"])
                        self.assertEqual(other.get(f"{root}/{task}").status_code, 404)
                    invalid = admin.post(endpoint, json=room)
                    self.assertEqual(invalid.status_code, 409, invalid.text)
                    self.assertIn("第 1 题", invalid.json()["detail"])
                    self.assertEqual(other.post(endpoint, json=room).status_code, 404)
                finally:
                    with self.factory.begin() as db:
                        db.get(PaperVersionBinding, version).stage = stage
        # Restoring the archived record suffices, without mutating the original import.
        self.assertTrue(admin.get(f"{root}/{task}").json()["items"][0]["selectable"])
        resumed = admin.post(f"{root}/{duplicate}/items", content=clone.getvalue())
        self.assertTrue(resumed.json()["selectable"])
        self.assertEqual(resumed.json()["question_version_id"], version)
        self.assertEqual(ready_ids().count(version), 1)
        self.sandbox.check_paper_image.return_value = False
        self.assertNotIn(version, ready_ids())
        self.assertEqual(admin.get(detail_path).status_code, 409)
        self.assertEqual(
            admin.get(f"{root}/{task}").json()["items"][0]["binding_status"], "pending"
        )
        unavailable = admin.post(endpoint, json=room)
        self.assertEqual(unavailable.status_code, 409, unavailable.text)
        self.assertIn("第 1 题的沙箱", unavailable.json()["detail"])
        self.sandbox.check_paper_image.return_value = True
        self.assertIn(version, ready_ids())
        self.assertTrue(admin.get(f"{root}/{task}").json()["items"][0]["selectable"])
        response = admin.post(endpoint, json=room)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["room"]["stage_count"], 1)
        self.sandbox.check_paper_image.return_value = False
        replay = admin.post(endpoint, json=room)
        replay.raise_for_status()
        self.assertEqual(replay.json()["room"]["id"], response.json()["room"]["id"])

    def test_concurrent_retries_preserve_version(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(self.bind, [self.data, self.data]))
        self.assertEqual(results[0], results[1])
        with self.assertRaises(PaperBindingError) as error:
            self.bind(self.data.model_copy(update={"title": "revised"}))
        self.assertEqual(error.exception.code, "VERSION_CONFLICT")
        with self.factory() as db:
            self.assertEqual(resolve_bound_versions(db, ["pending"]), {"pending": None})

    def test_facet_binding_rejects_crossed_materials_and_changed_cap(self):
        facet = self.imports["facet-pagination"]
        for field in (
            "source_commit",
            "task_text",
            "interview",
            "writable",
            "grading_profile",
            "public_test_sha256",
        ):
            with (
                self.subTest(field=field),
                self.assertRaises(PaperBindingError) as error,
            ):
                self.bind(facet.model_copy(update={field: getattr(self.data, field)}))
            self.assertEqual(error.exception.code, "MATERIAL_MISMATCH")

        path = self.bundle / "manifest.json"
        original = path.read_bytes()
        for invalid in ("cap", "missing_core", "extra_core"):
            manifest = json.loads(original)
            objective = manifest["rules"]["facet-pagination-fixture"]
            if invalid == "cap":
                objective["failure_cap"] = None
            else:
                key = "links" if invalid == "missing_core" else "regression"
                criterion = next(c for c in objective["criteria"] if c["key"] == key)
                criterion["core"] = invalid == "extra_core"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(PaperBindingError) as error,
            ):
                self.bind(facet)
            self.assertEqual(error.exception.code, "GRADING_UNAVAILABLE")
        with self.factory() as db:
            self.assertIsNone(db.get(PaperVersionBinding, facet.question_version_id))

    def run_archived_room(self, task):
        data = self.imports[task]
        stage = self.bind(data)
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
        admin = self.admin_client()
        candidate, session = self.admit(admin, stage.question_version_id)
        return self.finish_code_room(admin, candidate, session, data, task)

    def admin_client(self, username="author"):
        admin = self.enterContext(
            TestClient(self.app, headers={"X-VibeEval-Request": "1"})
        )
        admin.post(
            "/api/v1/admin/login", json={"username": username, "password": "fixture"}
        ).raise_for_status()
        return admin

    def admit(self, admin, version):
        return self.enter_room(self.create_room(admin, version))

    def create_room(self, admin, version, *others):
        room = admin.post(
            "/api/v1/admin/r2/rooms",
            json={
                "candidate_name": "Fixture",
                "admission_expires_at": int(time.time()) + 3600,
                "request_key": uuid4().hex,
                "paper": {
                    "same_repository_only": True,
                    "items": [{"question_version_id": v} for v in (version, *others)],
                },
            },
        )
        room.raise_for_status()
        return room.json()

    def enter_room(self, room):
        candidate = self.enterContext(
            TestClient(self.app, headers={"X-VibeEval-Request": "1"})
        )
        candidate.get("/api/v1/sessions/current")
        admitted = candidate.post(
            "/api/v1/sessions/verify-token", json={"token": room["token"]}
        )
        admitted.raise_for_status()
        session = admitted.json()["session_id"]
        candidate.post(f"/api/v1/sessions/{session}/exam-access").raise_for_status()
        return candidate, session

    def test_repeated_version_isolates_agent_workspace_and_conversations(self):
        stage = self.bind()
        self.app.state.question_bank = SimpleNamespace(
            resolve_versions=lambda db, user, ids: resolve_bound_versions(db, ids)
        )
        self.enterContext(
            patch.dict(
                "stage_resource_support.FILES",
                self.release_files["column-statistics"],
                clear=True,
            )
        )
        version = stage.question_version_id
        candidate, session = self.enter_room(
            self.create_room(self.admin_client(), version, version)
        )
        state = self.flow.prepare(
            session, self.flow.current(session)["state_version"], "prepare"
        )
        path = self.data.writable[0]
        workspaces = set()
        previous = None
        for index in range(2):
            stage_id = state["current_stage"]["id"]
            state = self.flow.start(
                session, stage_id, state["state_version"], f"start-{index}"
            )
            phase = state["current_phase"]["id"]
            workspace = state["current_stage"]["workspace_id"]
            self.assertNotIn(workspace, workspaces)
            workspaces.add(workspace)
            conversations = f"/api/v2/phases/{phase}/agent/conversations"
            if previous:
                self.assertIn(candidate.get(previous).status_code, (403, 404, 409))
            self.assertEqual(candidate.get(conversations).json()["items"], [])
            candidate.post(conversations, json={}).raise_for_status()
            cid = candidate.get(conversations).json()["items"][0]["conversation_id"]
            self.assertEqual(
                self.resources.read(session, phase, path)["content"], "# baseline\n"
            )
            content = f"# independently edited {index}\n"
            self.resources.client.responses = [
                completion(
                    calls=(
                        (
                            "write_file",
                            {"path": path, "expected_version": 1, "content": content},
                        ),
                    )
                ),
                completion(),
            ]
            turn = candidate.post(
                f"{conversations}/{cid}/turns",
                json={"request_key": "edit", "text": "edit", "mode": "confirm_actions"},
            )
            turn.raise_for_status()
            run = f"{conversations}/{cid}/runs/{turn.json()['run_id']}"
            result = candidate.post(run + "/advance")
            result.raise_for_status()
            self.assertEqual(result.json()["status"], "waiting_approval")
            self.assertEqual(
                self.resources.read(session, phase, path)["content"], "# baseline\n"
            )
            iid = candidate.get(run + "/interactions").json()["items"][0][
                "interaction_id"
            ]
            candidate.post(
                f"{run}/interactions/{iid}/approval", json={"decision": "approve"}
            ).raise_for_status()
            self.assertEqual(
                candidate.post(run + "/advance").json()["status"], "completed"
            )
            self.assertEqual(
                self.resources.read(session, phase, path)["content"], content
            )
            state = self.flow.finish_phase(
                session, phase, state["state_version"], f"finish-{index}"
            )
            answer_phase = state["current_phase"]["id"]
            self.assertEqual(
                candidate.get(
                    f"/api/v2/phases/{answer_phase}/agent/conversations"
                ).status_code,
                403,
            )
            self.assertIn(candidate.get(conversations).status_code, (403, 404, 409))
            self.assertIn(
                candidate.get(run + "/interactions").status_code, (403, 404, 409)
            )
            previous = conversations
            for q in self.flow.get_questions(session, answer_phase):
                self.flow.save_answer(session, answer_phase, q["id"], 0, "答复")
            self.flow.submit(
                session,
                stage_id,
                self.flow.current(session)["state_version"],
                f"submit-{index}",
            )
            state = self.flow.current(session)
        self.assertEqual(state["status"], "completed")

    def finish_code_room(self, admin, candidate, session, data, task):
        self.enterContext(
            patch.dict(
                "stage_resource_support.FILES", self.release_files[task], clear=True
            )
        )
        state = self.flow.prepare(
            session, self.flow.current(session)["state_version"], "prepare"
        )
        stage_id = state["current_stage"]["id"]
        state = self.flow.start(session, stage_id, state["state_version"], "start")
        phase = state["current_phase"]["id"]
        current = candidate.get("/api/v2/attempts/current").json()
        self.assertEqual(current["current_stage"]["kind"], data.kind)
        self.assertEqual(
            current["current_phase"]["public_test_profile"], "datasette_unittest_v1"
        )
        run = f"/api/v2/phases/{phase}/test-run"
        self.assertEqual(
            candidate.post(run, json={"command": "from package"}).status_code, 422
        )
        with patch.object(self.sandbox, "run_command", None):
            unavailable = candidate.post(run, json={})
            self.assertEqual(unavailable.status_code, 503)
            self.assertIn("TEST_RUN_UNAVAILABLE", unavailable.text)
        result = candidate.post(run, json={})
        result.raise_for_status()
        self.assertEqual(
            self.sandbox.calls[-1][2],
            'python -m unittest discover -s tests -p "test_*.py" -v',
        )
        self.assertEqual(
            self.flow.get_questions(session, phase)[0]["body"], data.task_text
        )
        self.assertEqual(tuple(self.sandbox.calls[0][1].writable_files), data.writable)
        state = self.flow.finish_phase(session, phase, state["state_version"], "finish")
        phase = state["current_phase"]["id"]
        self.assertIsNone(state["current_phase"]["public_test_profile"])
        self.assertEqual(
            candidate.post(f"/api/v2/phases/{phase}/test-run", json={}).status_code, 403
        )
        questions = self.flow.get_questions(session, phase)
        self.assertEqual(tuple(q["body"] for q in questions), data.interview)
        for q in questions:
            self.flow.save_answer(session, phase, q["id"], 0, "答复")
        receipt = self.flow.submit(
            session, stage_id, self.flow.current(session)["state_version"], "submit"
        )
        endpoint = "/api/v1/admin/r2/submissions/" + receipt["id"]
        materials = admin.post(endpoint + "/four-stage/materials")
        materials.raise_for_status()
        meta = materials.json()["metadata"]
        self.assertEqual(materials.json()["task_prompts"][0]["body"], data.task_text)
        self.assertEqual(materials.json()["questions"], questions)
        sealed = admin.get(endpoint + "/sealed-code")
        sealed.raise_for_status()
        self.assertEqual(
            materials.json()["file_changes"], sealed.json()["file_changes"]
        )
        self.assertEqual(meta["question_version_id"], data.question_version_id)
        self.assertEqual(
            rule_for(meta, self.resources)["fingerprint"], meta["objective_sha256"]
        )
        self.assertEqual(admin.get(endpoint).json()["objective_max"], 70)
        self.assertNotIn("private fixture", materials.text + str(questions))
        return admin, endpoint, meta

    def test_changed_files_never_expose_unsubmitted_paths_or_infer_missing_sources(
        self,
    ):
        from app.admin.stage_evaluation import sealed_file_changes

        files = [{"path": name, "content": "新内容"} for name in ("a", "b", "c", "d")]
        db = Mock()
        db.scalar.return_value = {
            "a": hashlib.sha256("新内容".encode()).hexdigest(),
            "b": hashlib.sha256("原文".encode()).hexdigest(),
            "c": "invalid",
            "hidden": "0" * 64,
        }
        meta = {"stage_id": "stage", "session_id": "session"}
        self.assertEqual(
            sealed_file_changes(db, meta, files), [{"path": "b", "diff": None}]
        )
        db.scalar.return_value = None
        self.assertIsNone(sealed_file_changes(db, meta, files))
        meta["grading_ref"] = "paper-rule:test"
        with patch("app.admin.stage_evaluation.archived_objective") as load:
            base = {
                **dict.fromkeys("abcd", "新内容"),
                "a": "旧内容",
                "private.py": "hidden",
            }
            load.return_value = {"baseline": base}
            edits = sealed_file_changes(db, meta, files)
            self.assertEqual([item["path"] for item in edits], ["a"])
            self.assertIn("-旧内容", edits[0]["diff"])
            self.assertIn("+新内容", edits[0]["diff"])
            self.assertNotIn("hidden", str(edits))
            load.side_effect = HTTPException(409)
            self.assertIsNone(sealed_file_changes(db, meta, files))

    def test_room_uses_archived_workspace_questions_and_marking(self):
        _, _, meta = self.run_archived_room("column-statistics")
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

    def upload_tinydb(self, admin, key, kind, commit, materials, profile, hashes):
        root = "/api/v1/admin/r2/authoring"
        task = admin.post(root, json={"request_key": str(uuid4())}).json()["id"]
        manifest = dict(
            task_id=task,
            item_key=key,
            schema_version=1,
            title="TinyDB " + uuid4().hex,
            kind=kind,
            repository="TinyDB",
            source_version=commit,
        )
        data = BytesIO()
        with ZipFile(data, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest))
            z.writestr("QUESTION.md", document(kind))
            for name, content in materials.items():
                z.writestr("materials/" + name, content)
            if profile is not None:
                z.writestr(
                    "materials/tinydb-binding.json",
                    json.dumps(
                        {
                            "grading_profile": profile,
                            "file_sha256": hashes,
                        }
                    ),
                )
        reply = admin.post(f"{root}/{task}/items", content=data.getvalue())
        reply.raise_for_status()
        return reply.json()

    def test_tinydb_authored_room_preserves_reading_answers_and_text_rubric(self):
        admin = self.admin_client()
        release = json.loads(r2_exam.MANIFEST.read_bytes())
        files = r2_exam.source_files("01-explore")

        def upload(commit, hashes):
            return self.upload_tinydb(
                admin,
                "tinydb-understanding",
                "repository_understanding",
                commit,
                {
                    "START.md": (r2_exam.PACKAGE / "01-explore/START.md").read_bytes(),
                    "QUESTIONS.md": (
                        r2_exam.PACKAGE / "02-answer/QUESTIONS.md"
                    ).read_bytes(),
                },
                "tinydb-pilot-v1/onboarding",
                hashes,
            )

        for commit, hashes, field in [
            ("0" * 40, files, "source.commit"),
            (release["source_commit"], {}, "workspace.files"),
        ]:
            item = upload(commit, hashes)
            self.assertEqual(item["binding_status"], "failed")
            self.assertIn(field, item["message"])
        ready = upload(release["source_commit"], files)
        self.assertEqual(ready["binding_status"], "ready", ready)
        version = ready["question_version_id"]
        self.resources.specs.clear()
        self.flow.questions.items.clear()
        candidate, session = self.admit(admin, version)
        state = self.flow.prepare(
            session, self.flow.current(session)["state_version"], "prepare"
        )
        stage = state["current_stage"]["id"]
        state = self.flow.start(session, stage, state["state_version"], "start")
        phase = state["current_phase"]["id"]
        self.assertEqual(state["current_stage"]["kind"], "repository_understanding")
        self.assertEqual(self.resources.runtime_for(phase).policy.mode, "read_only")
        conversations = f"/api/v2/phases/{phase}/agent/conversations"
        candidate.post(conversations, json={}).raise_for_status()
        cid = candidate.get(conversations).json()["items"][0]["conversation_id"]
        denied = candidate.post(
            f"{conversations}/{cid}/turns",
            json={"request_key": "edit", "text": "edit", "mode": "confirm_actions"},
        )
        self.assertEqual(denied.status_code, 422)
        self.assertTrue(self.sandbox.calls[0][1].read_only)
        self.assertEqual(set(self.sandbox.calls[0][1].allowed_files), set(files))
        self.assertEqual(
            set(state["capabilities"]),
            {"read_repository", "read_notes", "edit_notes", "use_agent"},
        )
        reading = candidate.get(f"/api/v2/phases/{phase}/questions").json()["items"]
        self.assertEqual([q["id"] for q in reading], ["explore"])
        self.flow.save_notes(session, phase, 0, "我的阅读笔记")
        state = self.flow.finish_phase(
            session, phase, self.flow.current(session)["state_version"], "finish"
        )
        phase = state["current_phase"]["id"]
        self.assertEqual(
            set(state["capabilities"]),
            {"read_repository", "read_notes", "edit_answers"},
        )
        self.assertEqual(self.flow.notes(session, phase)["value"], "我的阅读笔记")
        questions = self.flow.get_questions(session, phase)
        self.assertEqual([q["id"] for q in questions], ["q1", "q2", "q3", "q4", "q5"])
        for q in questions:
            self.flow.save_answer(session, phase, q["id"], 0, "已回答 " + q["title"])
        receipt = self.flow.submit(
            session, stage, self.flow.current(session)["state_version"], "submit"
        )
        marking = f"/api/v1/admin/r2/submissions/{receipt['id']}/four-stage/"
        with self.factory() as db:
            self.assertEqual(
                db.execute(
                    r2_marking_worker.pending_query(self.exam.version, session)
                ).all(),
                [(receipt["id"], False, True)],
            )
        response = admin.post(marking + "materials")
        response.raise_for_status()
        materials = response.json()
        self.assertEqual(materials["metadata"]["question_version_id"], version)
        self.assertEqual(materials["metadata"]["kind"], "text")
        self.assertEqual(materials["answers"]["q1"], "已回答 " + questions[0]["title"])
        self.assertEqual(materials["task_prompts"][0]["phase"], "仓库探索")
        self.assertEqual(materials["file_changes"], [])
        scores = {c["key"]: c["maximum"] for c in materials["rubric"]}
        self.assertEqual(sum(scores.values()), 100)
        scores["Q1.1"] -= 1
        body = {
            "revision": materials["revision"],
            "scores": scores,
            "reason": "逐项核对文字答卷",
        }
        review = admin.post(marking + "review", json=body)
        review.raise_for_status()
        self.assertEqual(review.json()["final"], 99)
        revision = admin.post(marking + "materials").json()["exam"]["revision"]
        published = admin.post(
            marking + "publish", json={"confirm": True, "revision": revision}
        )
        published.raise_for_status()
        self.assertEqual(published.json()["total"], 99)
        self.assertEqual(admin.post(marking + "review", json=body).status_code, 409)

    def test_tinydb_review_archive_from_import_to_publication(self):
        admin = self.admin_client()
        commit = json.loads(r2_exam.MANIFEST.read_bytes())["source_commit"]
        files = r2_exam.source_files("03-review")
        brief = (r2_exam.PACKAGE / "03-review/REVIEW.md").read_bytes()
        profile = "tinydb-pilot-v1/review"

        def upload(hashes=files, text=brief, grading=profile):
            return self.upload_tinydb(
                admin,
                "tinydb-review",
                "code_review",
                commit,
                {"REVIEW.md": text},
                grading,
                hashes,
            )

        self.assertEqual(upload(grading=None)["binding_status"], "pending")
        for args, field in [
            ({"hashes": r2_exam.source_files("01-explore")}, "workspace.files"),
            ({"grading": "tinydb-pilot-v1/onboarding"}, "grading.profile"),
            ({"text": brief + b"changed"}, "candidate.task"),
        ]:
            item = upload(**args)
            self.assertEqual(item["binding_status"], "failed", item)
            self.assertIn(field, item["message"])
        ready = upload()
        self.assertEqual(ready["binding_status"], "ready", ready)
        version = ready["question_version_id"]
        catalogue = admin.get(
            "/api/v1/admin/r2/questions?scope=mine&import_status=ready"
        )
        catalogue.raise_for_status()
        self.assertIn(
            version, [item["question_version_id"] for item in catalogue.json()["items"]]
        )
        self.resources.specs.clear()
        self.flow.questions.items.clear()
        source = {
            path: r2_exam.checked_source("03-review", path, sha).decode("utf-8")
            for path, sha in files.items()
        }
        self.enterContext(
            patch.dict("stage_resource_support.FILES", source, clear=True)
        )
        candidate, session = self.admit(admin, version)
        state = self.flow.prepare(
            session, self.flow.current(session)["state_version"], "prepare"
        )
        stage = state["current_stage"]["id"]
        state = self.flow.start(session, stage, state["state_version"], "start")
        self.assertEqual(state["current_stage"]["kind"], "code_review")
        view = self.sandbox.calls[0][1]
        self.assertTrue(view.read_only)
        self.assertEqual(set(view.allowed_files), set(files))
        self.assertEqual(set(state["capabilities"]), {"read_repository"})
        phase = state["current_phase"]["id"]
        endpoint = f"/api/v2/phases/{phase}"
        table = "repository/tinydb/table.py"
        response = candidate.get(endpoint + "/file", params={"path": table})
        response.raise_for_status()
        self.assertEqual(response.json()["content"], source[table])
        reading = candidate.get(endpoint + "/questions").json()["items"]
        self.assertEqual([q["id"] for q in reading], ["inspect"])
        self.assertIn(table, reading[0]["body"])
        self.assertNotIn("FINDINGS.md", reading[0]["body"])
        self.assertEqual(candidate.get(endpoint + "/answers").status_code, 403)
        self.assertEqual(candidate.get(endpoint + "/notes").status_code, 403)

        state = self.flow.finish_phase(
            session, phase, self.flow.current(session)["state_version"], "finish"
        )
        self.assertEqual(
            set(state["capabilities"]), {"read_repository", "edit_answers"}
        )
        endpoint = "/api/v2/phases/" + state["current_phase"]["id"]
        questions = candidate.get(endpoint + "/questions").json()["items"]
        self.assertEqual([q["id"] for q in questions], ["findings"])
        fields = questions[0]["answer_schema"]["properties"]["reports"]["items"][
            "required"
        ]
        self.assertEqual(fields, ["location", "trigger", "actual", "expected", "cause"])
        report = dict(
            zip(
                fields,
                [
                    "Table._update_table",
                    "先查询再更新",
                    "查询仍读到旧值",
                    "读到更新值",
                    "缓存未清理",
                ],
                strict=True,
            )
        )

        def save(value):
            return candidate.put(
                endpoint + "/answers/findings",
                json={"expected_revision": 0, "value": value},
            )

        for invalid in [
            {"conclusion": "found", "reports": [report] * 6},
            {"conclusion": "found", "reports": [{**report, "trigger": "a" * 1201}]},
            {"conclusion": "found", "reports": [{"location": "only"}]},
            {"conclusion": "none", "reports": [report]},
        ]:
            self.assertEqual(save(invalid).status_code, 422)
        valid = {"conclusion": "found", "reports": [report]}
        save(valid).raise_for_status()
        self.assertEqual(
            candidate.get(endpoint + "/answers").json()["findings"]["value"], valid
        )
        receipt = self.flow.submit(
            session, stage, self.flow.current(session)["state_version"], "submit"
        )

        marking = f"/api/v1/admin/r2/submissions/{receipt['id']}/four-stage/"
        with self.factory() as db:
            self.assertEqual(
                db.execute(
                    r2_marking_worker.pending_query(self.exam.version, session)
                ).all(),
                [(receipt["id"], False, True)],
            )
        response = admin.post(marking + "materials")
        response.raise_for_status()
        materials = response.json()
        self.assertEqual(materials["metadata"]["question_version_id"], version)
        self.assertEqual(materials["metadata"]["kind"], "text")
        self.assertEqual(materials["answers"], {"findings": valid})
        self.assertEqual(materials["questions"], questions)
        self.assertFalse(materials["components"].get("objective"))
        maxima = {c["key"]: c["maximum"] for c in materials["rubric"]}
        self.assertEqual(
            [
                sum(v for k, v in maxima.items() if k.startswith(prefix))
                for prefix in ("R1.", "R2.")
            ],
            [50, 50],
        )
        private = json.loads((r2_exam.MANIFEST.parent / "rubric-v1.json").read_bytes())
        for finding in private["review"]:
            self.assertNotIn(finding["reference"], str(questions) + str(reading))
        body = {
            "revision": materials["revision"],
            "reason": "报告说明了第一处问题",
            "scores": {k: v if k.startswith("R1.") else 0 for k, v in maxima.items()},
        }
        review = admin.post(marking + "review", json=body)
        review.raise_for_status()
        self.assertEqual(review.json()["final"], 50)
        revision = admin.post(marking + "materials").json()["exam"]["revision"]
        publication = admin.post(
            marking + "publish", json={"confirm": True, "revision": revision}
        )
        publication.raise_for_status()
        self.assertEqual(publication.json()["total"], 50)
        self.assertEqual(
            admin.post(marking + "materials").json()["exam"]["publication"]["total"], 50
        )
        self.assertEqual(admin.post(marking + "review", json=body).status_code, 409)

    def test_fixed_four_stage_published_room_reopens_each_sealed_answer(self):
        admin = self.admin_client()
        rooms = "/api/v1/admin/r2/rooms"
        template = admin.get(rooms).json()["meta"]["current_template"]
        room = admin.post(
            rooms,
            json={
                "candidate_name": "历史固定卷",
                "template_version": template["version"],
                "request_key": uuid4().hex,
                "admission_expires_at": int(time.time()) + 3600,
            },
        )
        room.raise_for_status()
        _, session = self.enter_room(room.json())
        state = self.flow.current(session)
        self.flow.prepare(session, state["state_version"], uuid4().hex)
        submissions = []
        for stage in self.exam.stages:
            files = self.release_files.get(stage.key, {})
            with patch.dict("stage_resource_support.FILES", files, clear=True):
                state = self.flow.current(session)
                sid = state["current_stage"]["id"]
                state = self.flow.start(
                    session, sid, state["state_version"], uuid4().hex
                )
                state = self.flow.finish_phase(
                    session,
                    state["current_phase"]["id"],
                    state["state_version"],
                    uuid4().hex,
                )
                phase = state["current_phase"]["id"]
                questions = self.flow.get_questions(session, phase)
                answers = {}
                for q in questions:
                    value = (
                        {"conclusion": "none", "reports": []}
                        if q["id"] == "findings"
                        else f"{stage.key}/{q['id']}"
                    )
                    self.flow.save_answer(session, phase, q["id"], 0, value)
                    answers[q["id"]] = value
                receipt = self.flow.submit(
                    session,
                    sid,
                    self.flow.current(session)["state_version"],
                    uuid4().hex,
                )
                submissions.append((receipt["id"], questions, answers))

        def pending(version):
            with self.factory() as db:
                return db.execute(
                    r2_marking_worker.pending_query(version, session)
                ).all()

        self.assertEqual(pending("other-edition"), [])
        self.assertEqual(
            pending(self.exam.version),
            [
                (item[0], stage.submission_kind == "code", True)
                for item, stage in zip(submissions, self.exam.stages, strict=True)
            ],
        )
        # Restore a historical publication independently of mutable grading jobs.
        rows = [
            {"title": stage.title, "score": score, "submission_id": item[0]}
            for stage, item, score in zip(
                self.exam.stages, submissions, (75, 50, 84, 90), strict=True
            )
        ]
        record = dict(
            stages=rows, total=299, revision="a" * 64, examiner="author", published_at=1
        )
        with self.factory.begin() as db:
            db.add(ExamGradePublication(session_id=session, record=record))
        self.assertEqual(pending(self.exam.version), [])
        listing = admin.get(rooms, params={"q": "历史固定卷"})
        listing.raise_for_status()
        item = next(
            item
            for item in listing.json()["items"]
            if item["id"] == room.json()["room"]["id"]
        )
        self.assertTrue(item["grading"]["published"])
        self.assertFalse(item["grading"]["needs_review"])
        self.assertEqual(item["grading"]["published_total"], 299)
        detail = admin.get(rooms + "/" + item["id"])
        detail.raise_for_status()
        self.assertEqual(detail.json()["grading"], item["grading"])
        for submission, questions, answers in submissions:
            result = admin.post(
                f"/api/v1/admin/r2/submissions/{submission}/four-stage/materials"
            )
            result.raise_for_status()
            data = result.json()
            self.assertEqual(data["exam"]["publication"], record)
            self.assertEqual(data["exam"]["stages"], rows)
            self.assertEqual(data["answers"], answers)
            self.assertEqual(data["questions"], questions)

    def test_review_upgrade_preserves_each_rooms_prompt_answers_and_rubric(self):
        admin = self.admin_client()
        release = json.loads(r2_exam.MANIFEST.read_bytes())
        rubric = json.loads((r2_exam.MANIFEST.parent / "rubric-v1.json").read_bytes())
        brief = (r2_exam.PACKAGE / "03-review/REVIEW.md").read_text(encoding="utf-8")

        def create(text):
            item = self.upload_tinydb(
                admin,
                "tinydb-review",
                "code_review",
                release["source_commit"],
                {"REVIEW.md": text},
                "tinydb-pilot-v1/review",
                r2_exam.source_files("03-review"),
            )
            self.assertEqual(item["binding_status"], "ready", item)
            version = item["question_version_id"]
            return version, self.create_room(admin, version)

        old = create(brief)
        # Publish a second fixture release of the same exercise before either candidate enters.
        revised = "第二版审阅范围\n\n" + brief
        release["files"]["03-review/REVIEW.md"] = hashlib.sha256(
            revised.encode()
        ).hexdigest()
        rubric["review"][0]["reference"] += "（第二版评分说明）"
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "package-manifest-v1.json").write_text(
            json.dumps(release), encoding="utf-8"
        )
        (root / "rubric-v1.json").write_text(json.dumps(rubric), encoding="utf-8")
        stage = next(s for s in self.exam.stages if s.key == "tinydb-review")
        ref = self.flow.questions.register(
            stage.task_version, [r2_exam.review_question(revised)]
        )
        phases = (
            stage.phases[0],
            stage.phases[1].model_copy(update={"question_ref": ref}),
        )
        updated = stage.model_copy(update={"phases": phases})
        with (
            patch("app.admin.tinydb_binding.ROOT", root),
            patch.object(
                self.app.state,
                "datasette_definition",
                self.exam.model_copy(update={"stages": (updated,)}),
            ),
        ):
            new = create(revised)
        self.assertNotEqual(old[0], new[0])
        self.resources.specs.clear()
        self.flow.questions.items.clear()
        history = []
        for second, (version, room) in enumerate((old, new)):
            with self.subTest(version=version):
                _, session = self.enter_room(room)
                state = self.flow.prepare(
                    session, self.flow.current(session)["state_version"], "prepare"
                )
                stage_id = state["current_stage"]["id"]
                state = self.flow.start(
                    session, stage_id, state["state_version"], "start"
                )
                phase = state["current_phase"]["id"]
                self.assertEqual(
                    "第二版审阅范围"
                    in self.flow.get_questions(session, phase)[0]["body"],
                    bool(second),
                )
                state = self.flow.finish_phase(
                    session, phase, state["state_version"], "finish"
                )
                phase = state["current_phase"]["id"]
                value = {"conclusion": "undecided" if second else "none", "reports": []}
                self.flow.save_answer(session, phase, "findings", 0, value)
                receipt = self.flow.submit(
                    session,
                    stage_id,
                    self.flow.current(session)["state_version"],
                    "submit",
                )
                url = f"/api/v1/admin/r2/submissions/{receipt['id']}/four-stage/"
                materials = admin.post(url + "materials")
                materials.raise_for_status()
                data = materials.json()
                self.assertEqual(data["metadata"]["question_version_id"], version)
                self.assertEqual(
                    "第二版审阅范围" in data["questions"][0]["body"], bool(second)
                )
                self.assertEqual(
                    "第二版评分说明" in data["rubric"][0]["label"], bool(second)
                )
                self.assertEqual(data["answers"]["findings"], value)
                admin.post(
                    url + "review",
                    json={
                        "revision": data["revision"],
                        "scores": {c["key"]: 0 for c in data["rubric"]},
                        "reason": "按本版报告逐项核对",
                    },
                ).raise_for_status()
                revision = admin.post(url + "materials").json()["exam"]["revision"]
                admin.post(
                    url + "publish", json={"revision": revision, "confirm": True}
                ).raise_for_status()
                history.append((url, data))
        for url, original in history:
            reopened = admin.post(url + "materials").json()
            self.assertEqual(reopened["exam"]["publication"]["total"], 0)
            for field in ("questions", "answers", "rubric"):
                self.assertEqual(reopened[field], original[field])

    def test_facet_public_regressions_and_published_score(self):
        admin, endpoint, meta = self.run_archived_room("facet-pagination")
        self.sandbox.check_paper_image.assert_called_with("sha256:" + "b" * 64)
        rule = rule_for(meta, self.resources)
        for failed, score, cap in (
            ("counts", 50, 50),
            ("links", 45, 50),
            (None, 70, None),
        ):
            with self.subTest(failed=failed):
                report = trusted_tests(FacetResponses(failed), rule)
                self.assertEqual(
                    (report["status"], report["score"], report["cap"]),
                    ("completed", score, cap),
                )

        # Run the actual scanner, grading services and validators. Substitute
        # only the sandbox execution and model response, never the stored scores.
        self.app.state.datasette_definition = self.exam
        sid = meta["submission_id"]
        session = meta["session_id"]
        marking = endpoint + "/four-stage/"
        initial = admin.post(marking + "materials").json()
        draft = dict(
            process_only=True,
            revision=initial["revision"],
            scores={"process.total": 8},
            reason="已核对修改",
        )
        invalid = {**draft, "scores": {"process.total": 8, "q1.trigger": 4}}
        self.assertEqual(admin.post(marking + "review", json=invalid).status_code, 422)
        saved = admin.post(marking + "review", json=draft)
        saved.raise_for_status()
        self.assertIsNone(saved.json()["final"])
        self.assertEqual(admin.post(marking + "review", json=draft).status_code, 409)
        interim = admin.post(marking + "materials").json()
        self.assertEqual(
            interim["components"]["process_review"]["scores"], draft["scores"]
        )
        self.assertNotIn("examiner_review", interim["components"])
        self.assertFalse(interim["exam"]["ready"])
        self.assertEqual(
            admin.post(
                marking + "publish",
                json={"confirm": True, "revision": interim["exam"]["revision"]},
            ).status_code,
            409,
        )
        marks = {
            "q1": {"trigger": 4, "cause": 4, "check": 2},
            "q2": {"coverage": 4, "risk": 3, "followup": 3},
        }
        answer = json.dumps(
            {
                "marks": [
                    dict(
                        key=f"{qid}.{key}",
                        score=points,
                        reason="引用核对",
                        quote="答复",
                        evidence=(
                            [
                                {
                                    "path": "datasette/facets.py",
                                    "first_line": 1,
                                    "last_line": 1,
                                }
                            ]
                            if key in ("check", "coverage")
                            else []
                        ),
                    )
                    for qid, criteria in marks.items()
                    for key, points in criteria.items()
                ],
                "review_note": "",
            }
        )
        model = AsyncMock(return_value={"choices": [{"message": {"content": answer}}]})
        with (
            patch(
                "app.admin.stage_evaluation.evaluate",
                side_effect=lambda files, bound, image, url: trusted_tests(
                    FacetResponses("links"), bound
                ),
            ) as evaluate,
            patch(
                "app.grading.four_worker.load_settings",
                return_value=self.resources.settings,
            ),
            patch("app.grading.four_worker.LLMClient.complete", model),
        ):
            self.assertEqual(r2_marking_worker.sweep(self.app, session_id=session), 1)
            self.assertEqual(r2_marking_worker.sweep(self.app, session_id=session), 0)
            # A manual request must reuse the same immutable objective report.
            objective = admin.post(endpoint + "/evaluate")
            objective.raise_for_status()
            evaluate.assert_called_once()
            model.assert_awaited_once()
        self.assertEqual(objective.json()["score"], 45)
        with self.factory() as db:
            row = db.get(StageGradingJob, sid)
            self.assertEqual(
                row.components["answers"]["status"],
                "suggested",
                row.components["answers"],
            )
        updated = admin.post(marking + "materials").json()
        self.assertFalse(updated["exam"]["ready"])
        self.assertEqual(
            updated["components"]["process_review"]["scores"], draft["scores"]
        )
        revision = updated["revision"]
        review = admin.post(
            marking + "review",
            json={
                "revision": revision,
                "scores": {"process.total": 10},
                "reason": "核对历史缺陷封顶",
            },
        )
        review.raise_for_status()
        result = review.json()
        self.assertEqual((result["raw"], result["cap"], result["final"]), (75, 50, 50))
        final = admin.post(marking + "materials").json()
        self.assertNotIn("process_review", final["components"])
        self.assertEqual(
            admin.post(
                marking + "review", json={**draft, "revision": final["revision"]}
            ).status_code,
            409,
        )
        revision = final["exam"]["revision"]
        publication = admin.post(
            marking + "publish", json={"revision": revision, "confirm": True}
        )
        publication.raise_for_status()
        self.assertEqual(publication.json()["total"], 50)
