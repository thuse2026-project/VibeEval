"""Opt-in integration probe. Only run against a disposable PostgreSQL database.

Uses the existing preview sandbox, a fixture-specific binder, and manual test
scores. Never register this Markdown adapter in an application or accept arbitrary ZIPs.
"""

import json
import os
import re
import tempfile
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import test_paper_binding as integration
from authored_paper_preview import PaperPreviewSandbox
from test_question_authoring import ROOT, skill_packer

from app.admin.authoring_package import question_version_id, read_package
from app.admin.paper_binding import save_binding
from app.exam_flow.tinydb_materials import review_question, text_question
from app.exam_flow.types import PublicQuestion, digest
from app.grading.paper_rules import AnswerCriterion, PaperRule
from examples import r2_exam

REPO = Path(__file__).resolve().parents[2]
MANUAL = REPO / "docs/opencode-authoring/phase0/manual.md"
COMMIT = "edff96aeb2616402e9489d46e90a592c05565621"


def package(task, source, *, release=None, kind="repository_understanding"):
    with tempfile.TemporaryDirectory() as directory:
        document = Path(directory) / "QUESTION.md"
        document.write_bytes(source.read_text(encoding="utf-8").encode())
        output = document.with_suffix(".zip")
        materials = None
        if release is not None:
            materials = Path(directory) / "materials"
            materials.mkdir()
            (materials / "vibeeval-release.json").write_bytes(release)
        skill_packer().pack(
            SimpleNamespace(
                task=task,
                item="q1",
                kind=kind,
                title=document.read_text(encoding="utf-8")
                .splitlines()[0]
                .removeprefix("# "),
                repository="msiemens/tinydb",
                version=COMMIT,
                question=document,
                materials=materials,
                output=output,
            )
        )
        return output.read_bytes()


def prepare(document):
    # The reviewed lab documents have a deliberately restricted layout.
    def section(name):
        return document.split("## " + name + "\n", 1)[1].split("\n## ", 1)[0].strip()

    if "题型：代码审阅" in document.split("\n## ", 1)[0]:
        reading = PublicQuestion(
            id="inspect", title="阅读源码", body=section("阶段一公开材料")
        )
        report = review_question(section("阶段二公开材料")).model_dump(mode="json")
        rows = re.findall(
            r"^- (R\d+\.\w+) \| (\d+) \| (.+)$", section("私有评分与验证"), re.M
        )
        criteria = tuple(
            AnswerCriterion(
                key=key, maximum=int(points), label=body, answer_id=report["id"]
            )
            for key, points, body in rows
        )
        return {
            "inspect": [reading.model_dump(mode="json")],
            "review": [report],
        }, PaperRule(questions_sha256=digest([report]), criteria=criteria)

    reading = PublicQuestion(
        id="explore", title="仓库探索", body=section("阶段一公开材料")
    )
    heading, *parts = re.split(
        r"^### Q([1-5])：([^\n]+)\n", section("阶段二公开材料"), flags=re.M
    )
    assert len(parts) == 15
    questions = []
    for i in range(0, len(parts), 3):
        num, title, body = parts[i : i + 3]
        assert int(num) == i // 3 + 1 and body.strip()
        questions.append(
            text_question("q" + num, title, (heading + body).strip()).model_dump(
                mode="json"
            )
        )
    rows = re.findall(
        r"^- (Q[1-5]\.[12]) \| (10) \| (.+)$", section("私有评分与验证"), re.M
    )
    criteria = tuple(
        AnswerCriterion(
            key=key,
            label=label,
            maximum=int(points),
            answer_id=key.split(".")[0].lower(),
        )
        for key, points, label in rows
    )
    assert len({c.key for c in criteria}) == len(criteria) == 10
    assert sum(c.maximum for c in criteria) == 100
    return {
        "explore": [reading.model_dump(mode="json")],
        "answer": questions,
    }, PaperRule(questions_sha256=digest(questions), criteria=criteria)


def run(source=MANUAL, original_task=None):
    if not __debug__ or os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") != "1":
        raise RuntimeError("Requires an isolated test database")
    case = integration.BindingTests()
    try:
        case.setUp()
        case.resources.sandbox = PaperPreviewSandbox(case.release_files)
        # A previous ready item with the same content is still available to its
        # owner. Keep repeat runs independent without deleting test records.
        owner = "author"
        if original_task is None:
            owner = "probe_" + uuid4().hex[:12]
            accounts = case.app.state.auth.accounts
            accounts[owner] = dict(accounts["author"])
        admin = case.admin_client(owner)
        task = (
            original_task
            or admin.post(ROOT, json={"request_key": uuid4().hex})
            .raise_for_status()
            .json()["id"]
        )
        data = package(task, source)
        assert data == package(task, source)
        manifest, fingerprint = read_package(data)
        version = question_version_id(fingerprint)
        with ZipFile(BytesIO(data)) as archive:
            phases, rule = prepare(archive.read("QUESTION.md").decode())
        upload = f"{ROOT}/{task}/items"
        pending = admin.post(upload, content=data).raise_for_status().json()
        assert (
            pending["status"] == "imported" and pending["binding_status"] == "pending"
        )
        assert not pending["selectable"] and pending["question_version_id"] == version
        assert admin.get(f"{upload}/q1/package").raise_for_status().content == data

        def try_room(client):
            return client.post(
                "/api/v1/admin/r2/rooms",
                json={
                    "candidate_name": "Phase 0",
                    "admission_expires_at": int(time.time()) + 3600,
                    "request_key": uuid4().hex,
                    "paper": {
                        "same_repository_only": True,
                        "items": [{"question_version_id": version}],
                    },
                },
            )

        blocked = try_room(admin)
        assert blocked.status_code == 409
        assert "资源或评分规则尚未就绪" in blocked.json()["detail"]
        print(source.name, version, "baseline pending", blocked.status_code)

        def bind(db, app, meta, sha, raw):
            assert (meta, sha, raw) == (manifest, fingerprint, data)
            stage = next(s for s in case.exam.stages if s.key == "tinydb-understanding")
            spec = case.resources.specs[stage.resource_ref]
            assert (
                spec.file_sha256 == r2_exam.source_files("01-explore")
                and not spec.writable
            )
            assert (
                json.loads(r2_exam.MANIFEST.read_bytes())["source_commit"]
                == meta.source_version
            )
            return save_binding(
                db,
                app,
                stage,
                spec,
                rule,
                phases,
                metadata={
                    "question_version_id": version,
                    "title": meta.title,
                    "kind": meta.kind,
                    "repository_id": meta.repository,
                    "source_commit": meta.source_version,
                },
                fingerprint=sha,
            )

        with patch("app.admin.authoring.bind_import", bind):
            ready = admin.post(upload, content=data).raise_for_status().json()
        assert ready["selectable"] and ready["question_version_id"] == version, ready
        assert try_room(case.admin_client("other")).status_code == 404
        case.resources.specs.clear()
        case.flow.questions.items.clear()
        candidate, _ = case.admit(admin, version)
        examine(candidate, admin, phases, rule, version)
    finally:
        case.doCleanups()


def examine(candidate, admin, phases, rule, version):
    def get(url, **params):
        return candidate.get("/api/v2/" + url, params=params).raise_for_status().json()

    def command(path):
        current = get("attempts/current")
        return (
            candidate.post(
                "/api/v2/" + path,
                json={
                    "expected_state_version": current["state_version"],
                    "request_key": uuid4().hex,
                },
            )
            .raise_for_status()
            .json()
        )

    state = command("attempts/" + get("attempts/current")["attempt_id"] + "/prepare")
    stage = "stages/" + state["current_stage"]["id"]
    state = command(stage + "/start")
    reading = "phases/" + state["current_phase"]["id"]
    assert get(reading + "/questions")["items"] == phases["explore"]
    assert all(c.label not in str(phases["explore"]) for c in rule.criteria)
    get(reading + "/files")
    table = get(reading + "/file", path="repository/tinydb/table.py")
    assert "class Table" in table["content"]
    state = command(reading + "/finish")
    phase = "phases/" + state["current_phase"]["id"]
    questions = get(phase + "/questions")["items"]
    assert questions == phases["answer"]
    assert "use_agent" not in state["capabilities"]
    assert all(c.label not in str(questions) for c in rule.criteria)
    answers = {}
    for q in questions:
        answer = "测试作答 " + q["title"]
        answers[q["id"]] = answer
        candidate.put(
            "/api/v2/" + phase + "/answers/" + q["id"],
            json={"expected_revision": 0, "value": answer},
        ).raise_for_status()
    receipt = command(stage + "/submit")
    assert get(stage + "/submission")["content_sha256"] == receipt["content_sha256"]
    url = "/api/v1/admin/r2/submissions/" + receipt["id"] + "/four-stage/"

    def materials():
        return admin.post(url + "materials").raise_for_status().json()

    sealed = materials()
    assert sealed["metadata"]["question_version_id"] == version
    assert sealed["questions"] == questions
    assert sealed["answers"] == answers
    assert {line["key"]: line["label"] for line in sealed["rubric"]} == {
        c.key: c.label for c in rule.criteria
    }
    scores = {c.key: c.maximum for c in rule.criteria}
    scores["Q1.1"] = 3
    body = {
        "revision": sealed["revision"],
        "scores": scores,
        "reason": "阶段0测试分数，仅核对存取和发布",
    }
    assert (
        admin.post(url + "review", json=body).raise_for_status().json()["final"] == 93
    )
    admin.post(
        url + "publish",
        json={"confirm": True, "revision": materials()["exam"]["revision"]},
    ).raise_for_status()
    assert materials()["exam"]["publication"]["total"] == 93
    assert admin.post(url + "review", json=body).status_code == 409
    print(
        "bound, read repository, answered",
        len(questions),
        "prompts, sealed",
        receipt["content_sha256"][:12],
        "rubric",
        len(scores),
        "published 93, locked",
    )


if __name__ == "__main__":
    run()
