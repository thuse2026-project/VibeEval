"""Test-only candidate archive for a read-only R2 trial. No upload registration.

The caller supplies a platform-verified snapshot, a reviewed document and its
structured projection. An uploaded manifest is never the authority for any of them.
"""

import hashlib
import json
import re
from io import BytesIO
from zipfile import ZipFile

from app.admin.authoring_package import question_version_id, read_package
from app.admin.paper_binding import PaperBindingError, save_binding
from app.db.models import PaperVersionBinding
from app.exam_flow.tinydb_materials import review_question, text_question
from app.exam_flow.types import PublicQuestion, digest
from app.grading.four_worker import TEXT_PROMPT_VERSION, TEXT_SYSTEM, AnswerSuggestion


def candidate(document, stage, spec, phases, rule):
    """Freeze all external inputs before packing. Only the two text profiles."""
    profile = tuple(
        (p.key, p.duration_seconds, set(p.capabilities)) for p in stage.phases
    )
    reading = {"read_repository"}
    answering = reading | {"edit_answers"}
    if profile == (
        ("explore", 1200, reading | {"read_notes", "edit_notes", "use_agent"}),
        ("answer", 900, answering | {"read_notes"}),
    ):
        kind = "repository_understanding"
        expected = {f"q{i}": 20 for i in range(1, 6)}
    elif profile == (("inspect", 1200, reading), ("review", 600, answering)):
        kind = "code_review"
        expected = {"findings": 100}
    else:
        raise ValueError("unsupported phase permissions or durations")
    first, second = (p.key for p in stage.phases)
    if (
        stage.submission_kind != "text"
        or spec.task_version != stage.task_version
        or spec.writable
        or set(spec.files) != set(spec.file_sha256)
        or rule.objective_sha256
        or any(c.evidence_required for c in rule.criteria)
        or set(phases) != {first, second}
        or len(phases[first]) != 1
        or phases[first][0]["id"] != first
        or [q["id"] for q in phases[second]] != list(expected)
        or digest(phases[second]) != rule.questions_sha256
        or len({c.key for c in rule.criteria}) != len(rule.criteria)
        or {c.answer_id for c in rule.criteria} != set(expected)
    ):
        raise ValueError("inconsistent trial inputs")
    for key, total in expected.items():
        if sum(c.maximum for c in rule.criteria if c.answer_id == key) != total:
            raise ValueError("unbalanced question")
    for phase_key, items in phases.items():
        for item in items:
            q = PublicQuestion.model_validate(item)
            if not q.body.strip():
                raise ValueError("empty phase body")
            if phase_key == first:
                schema = {}
            elif kind == "code_review":
                schema = review_question(q.body).answer_schema
            else:
                schema = text_question(q.id, q.title, q.body).answer_schema
            if q.answer_schema != schema:
                raise ValueError("unexpected answer schema")
    public = "\n".join(
        f"{q['title']}\n{q['body']}" for items in phases.values() for q in items
    )
    # Regression tripwires for observed failures, not a semantic leak detector.
    if (
        re.search(r"评分依据|私有评分|参考答案|审核记录|(?:[QR]\d+\.\w+)\s*\|", public)
        or any(c.label in public for c in rule.criteria)
        or any(q["body"] in phases[first][0]["body"] for q in phases[second])
    ):
        raise ValueError("private or premature material")
    return {
        "format": "phase0-text-1",
        "kind": kind,
        "document_sha256": hashlib.sha256(document).hexdigest(),
        "stage": stage.model_dump(mode="json", exclude={"phases", "resource_ref"}),
        "phases": [
            p.model_dump(mode="json", exclude={"question_ref"}) for p in stage.phases
        ],
        "questions": phases,
        "resource": spec.model_dump(mode="json"),
        "marking": rule.model_dump(mode="json"),
        "worker": {
            "prompt": TEXT_PROMPT_VERSION,
            "system_sha256": digest(TEXT_SYSTEM),
            "schema_sha256": digest(AnswerSuggestion.model_json_schema()),
        },
    }


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def trial_binder(expected_zip, stage, spec, phases, rule):
    """Bind only the exact reviewed bytes in a disposable trial database."""
    manifest, fingerprint = read_package(expected_zip)
    version = question_version_id(fingerprint)
    with ZipFile(BytesIO(expected_zip)) as archive:
        document = archive.read("QUESTION.md")
        packed = archive.read("materials/vibeeval-release.json")
    if set(archive.namelist()) != {
        "manifest.json",
        "QUESTION.md",
        "materials/vibeeval-release.json",
    }:
        raise ValueError("unexpected trial material")

    def bind(db, app, meta, sha, raw):
        compiled = candidate(document, stage, spec, phases, rule)
        if (
            raw != expected_zip
            or (meta, sha) != (manifest, fingerprint)
            or meta.kind != compiled["kind"]
            or packed != canonical(compiled)
        ):
            raise PaperBindingError("MATERIAL_MISMATCH", "trial.inputs")
        metadata = {
            "question_version_id": version,
            "title": meta.title,
            "kind": meta.kind,
            "repository_id": meta.repository,
            "source_commit": meta.source_version,
        }
        bound = save_binding(
            db, app, stage, spec, rule, phases, metadata=metadata, fingerprint=sha
        )
        row = db.get(PaperVersionBinding, version)
        # save_binding can return an existing version. Never silently reuse a
        # different archive, even if it has the same package fingerprint.
        wanted = {
            **compiled["stage"],
            **metadata,
            "phases": [
                {**p, "question_ref": digest(phases[p["key"]])}
                for p in compiled["phases"]
            ],
            "resource_ref": "paper-resource:" + digest(compiled["resource"]),
            "grading_ref": "paper-rule:" + rule.fingerprint,
        }
        if (
            row.stage != wanted
            or row.spec != compiled["resource"]
            or row.questions != {digest(items): items for items in phases.values()}
            or row.marking != compiled["marking"]
            or row.objective != {}
        ):
            raise PaperBindingError("VERSION_CONFLICT", "trial.archive")
        return bound

    return bind
