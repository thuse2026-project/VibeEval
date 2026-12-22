import importlib.util
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.admin.accounts import hash_password
from app.admin.authoring_package import (
    DOCUMENT_SECTIONS,
    MAX_UPLOAD,
    TYPE_FIELDS,
    question_version_id,
    read_package,
)
from app.db.models import AuthoringItem, AuthoringTask
from app.exams.postgres import PostgresEntryStore
from app.main import create_app

ROOT = "/api/v1/admin/r2/authoring"
HEADER = {"X-VibeEval-Request": "1"}


def document(kind="repository_understanding"):
    fields = ("C1", "C2", "C3", "C4", "C5", *TYPE_FIELDS[kind])
    table = "\n".join(f"| {key} | Value | Source | Section |" for key in fields)
    sections = "\n".join(
        f"## {section}\n" + (table if i == 0 else "Fixture materials.") + "\n"
        for i, section in enumerate(DOCUMENT_SECTIONS)
    )
    return "# Fixture\n状态：可交付\n\n" + sections


def zip_item(
    task, item, *, repo="TinyDB", kind="repository_understanding", body=None, extra=None
):
    buffer = BytesIO()
    manifest = {
        "schema_version": 1,
        "task_id": task,
        "item_key": item,
        "title": f"Question {item}",
        "kind": kind,
        "repository": repo,
        "source_version": "e" * 40,
    }
    with ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        if body is not None:
            archive.writestr("QUESTION.md", body)
        if extra:
            archive.writestr(extra, "undesired file")
    return buffer.getvalue()


def login(client, name):
    return client.post(
        "/api/v1/admin/login",
        json={"username": name, "password": "fixture-password"},
    )


def skill_packer():
    script_path = (
        Path(__file__).resolve().parents[2]
        / ".agents/skills/vibeeval-question-authoring/scripts/pack_question.py"
    )
    spec = importlib.util.spec_from_file_location("pack_question", script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_published_column_example_keeps_the_same_version_across_tasks(tmp_path):
    # The Skill handoff records a version of the LF files. Preserve it even
    # when a Windows checkout uses CRLF, and never change bytes on import.
    root = Path(__file__).resolve().parents[2]
    example = root / "docs/examples/column-statistics-question.md"
    question = tmp_path / "QUESTION.md"
    question.write_bytes(example.read_text(encoding="utf-8").encode())
    materials = tmp_path / "materials"
    materials.mkdir()
    for name in ("README.md", "test_public.py"):
        source = root / "problems/datasette-r2/column-statistics" / name
        (materials / name).write_bytes(source.read_text(encoding="utf-8").encode())

    packer = skill_packer()
    for index in (1, 2):
        task = "author_" + uuid4().hex
        output = tmp_path / f"attempt-{index}.zip"
        packer.pack(
            SimpleNamespace(
                task=task,
                item="column-statistics",
                kind="feature_extension",
                title="Datasette 业务拓展 · 补齐列统计",
                repository="Datasette",
                version="sha256:0e4fc9e17bc9e49077183b4a7fb9622fdad3e45718c09a485ce95fbdff084070",
                question=question,
                materials=materials,
                output=output,
            )
        )
        manifest, fingerprint = read_package(output.read_bytes())
        assert manifest.task_id == task
        assert question_version_id(fingerprint) == (
            "authq_6d1884ee9a4083cecd9cba02160f317d0ba081938586e40380ffb3c58d38eac1"
        )


def test_authoring_task_round_trip(tmp_path):
    database = create_engine(f"sqlite:///{tmp_path / 'authoring.sqlite'}")
    AuthoringTask.__table__.create(database)
    AuthoringItem.__table__.create(database)
    app = create_app(
        accounts={
            name: {"name": name, "password_hash": hash_password("fixture-password")}
            for name in ("owner", "other")
        },
        entry_db=tmp_path / "entry.sqlite",
        entry_store=PostgresEntryStore(sessionmaker(database)),
        agent_enabled=False,
    )

    with (
        TestClient(app, headers=HEADER) as owner,
        TestClient(app, headers=HEADER) as other,
    ):
        assert owner.get(ROOT).status_code == 401
        assert login(owner, "owner").status_code == 200
        assert login(other, "other").status_code == 200
        assert TestClient(app, cookies=owner.cookies).get(ROOT).status_code == 403
        creation_key = {"request_key": str(uuid4())}
        created = owner.post(ROOT, json=creation_key)
        assert created.status_code == 201
        task = created.json()["id"]
        assert owner.post(ROOT, json=creation_key).json()["id"] == task
        assert other.post(ROOT, json=creation_key).json()["id"] != task
        assert other.get(f"{ROOT}/{task}").status_code == 404

        kit = owner.get(f"{ROOT}/kit")
        assert kit.status_code == 200 and kit.headers["cache-control"] == "no-store"
        with ZipFile(BytesIO(kit.content)) as archive:
            assert (
                "vibeeval-question-authoring/scripts/pack_question.py"
                in archive.namelist()
            )
            assert (
                "vibeeval-question-authoring/references/authoring-task.md"
                in archive.namelist()
            )

        endpoint = f"{ROOT}/{task}/items"
        failed = owner.post(endpoint, content=zip_item(task, "q2", repo="Datasette"))
        assert failed.status_code == 422
        assert failed.json()["status"] == "failed"
        assert "QUESTION.md" in failed.json()["message"]
        assert owner.get(f"{ROOT}/{task}").json()["items"] == [failed.json()]
        listed = owner.get(ROOT).json()
        assert listed["questions"] == []
        assert listed["tasks"] == [
            {**created.json(), "titles": ["Question q2"], "imported": 0, "failed": 1}
        ]
        assert other.get(ROOT).json()["tasks"][0]["failed"] == 0
        assert other.get(ROOT).json()["tasks"][0]["titles"] == []

        # A valid task/item identity survives validation errors in other fields.
        broken = BytesIO()
        with ZipFile(broken, "w") as archive:
            archive.writestr(
                "manifest.json",
                json.dumps({"task_id": task, "item_key": "q2", "schema_version": 1}),
            )
        incomplete = owner.post(endpoint, content=broken.getvalue())
        assert incomplete.status_code == 422 and incomplete.json()["item_key"] == "q2"
        assert "source_version" in incomplete.json()["message"]
        assert owner.get(f"{ROOT}/{task}").json()["items"] == [incomplete.json()]

        template = (
            Path(__file__).resolve().parents[2]
            / ".agents/skills/vibeeval-question-authoring/assets/QUESTION.md"
        )
        rejected = owner.post(
            endpoint,
            content=zip_item(task, "q2", body=template.read_text(encoding="utf-8")),
        )
        assert rejected.status_code == 422
        assert "可交付" in rejected.json()["message"]
        missing_info = document().replace("| U3 | Value | Source | Section |", "")
        rejected = owner.post(endpoint, content=zip_item(task, "q2", body=missing_info))
        assert rejected.status_code == 422 and "U3" in rejected.json()["message"]

        # Run the distributed packer and upload its actual output.
        module = skill_packer()
        question = tmp_path / "QUESTION.md"
        question.write_text(
            document().replace("Value", r"Value \| suffix"), encoding="utf-8"
        )
        output = tmp_path / "q1.zip"
        module.pack(
            SimpleNamespace(
                task=task,
                item="q1",
                kind="repository_understanding",
                title="TinyDB",
                repository="TinyDB",
                version="e" * 40,
                question=question,
                materials=None,
                output=output,
            )
        )
        first_bytes = output.read_bytes()
        first = owner.post(endpoint, content=first_bytes)
        assert first.status_code == 200
        assert first.json()["status"] == "imported"
        assert owner.post(endpoint, content=first_bytes).json() == first.json()
        assert other.post(endpoint, content=first_bytes).status_code == 404
        assert other.get(f"{endpoint}/q1/package").status_code == 404
        assert owner.get(f"{endpoint}/q1/package").content == first_bytes

        assert (
            owner.post(
                endpoint, content=zip_item(task, "q1", body=document())
            ).status_code
            == 409
        )
        wrong = owner.post(ROOT, json={"request_key": str(uuid4())}).json()["id"]
        assert (
            owner.post(
                endpoint, content=zip_item(wrong, "q3", body=document())
            ).status_code
            == 422
        )
        corrected = owner.post(
            endpoint,
            content=zip_item(
                task,
                "q2",
                repo="Datasette",
                kind="feature_extension",
                body=document("feature_extension"),
            ),
        )
        assert corrected.status_code == 200
        assert corrected.json()["status"] == "imported"
        summary = next(i for i in owner.get(ROOT).json()["tasks"] if i["id"] == task)
        assert summary["failed"] == 0 and summary["imported"] == 2
        assert set(summary["titles"]) == {"TinyDB", "Question q2"}
        assert len(owner.get(f"{ROOT}/{task}").json()["items"]) == 2
        assert {q["repository"] for q in owner.get(ROOT).json()["questions"]} == {
            "TinyDB",
            "Datasette",
        }
        assert other.get(ROOT).json()["questions"] == []

        version = corrected.json()["question_version_id"]
        catalogue = "/api/v1/admin/r2/questions?scope=mine"
        assert version in [
            q["question_version_id"] for q in owner.get(catalogue).json()["items"]
        ]
        assert owner.get(catalogue + "&import_status=ready").json()["items"] == []
        assert other.get(catalogue).json()["items"] == []

        # Importing the same reviewed content under another task keeps its version ID.
        cloned = owner.post(
            f"{ROOT}/{wrong}/items",
            content=zip_item(
                wrong,
                "q2",
                repo="Datasette",
                kind="feature_extension",
                body=document("feature_extension"),
            ),
        )
        assert (
            cloned.status_code == 200
            and cloned.json()["question_version_id"] == version
        )
        assert (
            sum(
                q["question_version_id"] == version
                for q in owner.get(catalogue).json()["items"]
            )
            == 1
        )

        assert (
            owner.post(
                endpoint, content=zip_item(task, "q3", body=document(), extra="../x")
            ).status_code
            == 422
        )
        assert (
            owner.post(
                endpoint,
                content=zip_item(
                    task, "q3", body=document(), extra="materials/../../x"
                ),
            ).status_code
            == 422
        )
        assert owner.post(endpoint, content=b"x" * (MAX_UPLOAD + 1)).status_code == 413
        assert len(owner.get(f"{ROOT}/{task}").json()["items"]) == 2
