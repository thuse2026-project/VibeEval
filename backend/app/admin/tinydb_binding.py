"""Bind the released TinyDB reading and code-review exercises to an exam version."""

import hashlib
import json
from typing import Literal

from pydantic import ValidationError

from app.admin.paper_binding import (
    PaperBindingError,
    existing_binding,
    require_match,
    save_binding,
)
from app.exam_flow.tinydb_materials import (
    repository_files,
    review_question,
    understanding_questions,
)
from app.exam_flow.types import Contract, PublicQuestion, digest
from app.grading.four_rules import REVIEW, ROOT, onboarding_criteria, review_criteria
from app.grading.paper_rules import AnswerCriterion, PaperRule

TINYDB_STAGES = {
    "repository_understanding": "tinydb-understanding",
    "code_review": "tinydb-review",
}
PHASES = {
    "tinydb-understanding": (
        ("explore", {"read_repository", "read_notes", "edit_notes", "use_agent"}),
        ("answer", {"read_repository", "read_notes", "edit_answers"}),
    ),
    "tinydb-review": (
        ("inspect", {"read_repository"}),
        ("review", {"read_repository", "edit_answers"}),
    ),
}


class TinyDBReference(Contract):
    grading_profile: Literal["tinydb-pilot-v1/onboarding", "tinydb-pilot-v1/review"]
    file_sha256: dict[str, str]


def _released_text(archive, release, path, field):
    name = "materials/" + path.rsplit("/", 1)[-1]
    try:
        data = archive.read(name).replace(b"\r\n", b"\n")
    except KeyError as error:
        raise PaperBindingError("MATERIAL_MISMATCH", name) from error
    require_match(hashlib.sha256(data).hexdigest() == release["files"][path], field)
    return data.decode("utf-8")


def _public_materials(archive, release, review):
    if review:
        brief = _released_text(
            archive, release, "03-review/REVIEW.md", "candidate.task"
        )
        report = review_question(brief)
        # The final paragraph instructs the candidate to fill in the report.
        reading = PublicQuestion(
            id="inspect", title="阅读源码", body=report.body.rsplit("\n\n", 1)[0]
        )
        return reading, [report]
    task = _released_text(archive, release, "01-explore/START.md", "candidate.task")
    answers = _released_text(
        archive, release, "02-answer/QUESTIONS.md", "candidate.questions"
    )
    # The published introduction precedes the offline Cursor instructions.
    intro = "\n\n".join(task.split("\n\n")[1:3])
    return PublicQuestion(
        id="explore", title="仓库探索", body=intro
    ), understanding_questions(answers)


def _marking(release, public, review):
    try:
        rules = json.loads((ROOT / "rubric-v1.json").read_bytes())
        entries = review_criteria(rules) if review else onboarding_criteria(rules)
        criteria = tuple(
            AnswerCriterion(key=k, label=label, maximum=points, answer_id=qid)
            for k, label, points, qid in entries
        )
        keys = {c.key for c in criteria}
        if (
            rules["package_id"] != release["package_id"]
            or rules["source_commit"] != release["source_commit"]
            or len(keys) != len(criteria)
            or {c.answer_id for c in criteria} != {q["id"] for q in public}
        ):
            raise ValueError("invalid TinyDB rubric")
        if review:
            if keys != {f"{r}.{k}" for r in ("R1", "R2") for k in REVIEW} or any(
                sum(c.maximum for c in criteria if c.key.startswith(r + ".")) != 50
                for r in ("R1", "R2")
            ):
                raise ValueError("invalid review rubric")
        elif any(
            sum(c.maximum for c in criteria if c.answer_id == q["id"]) != 20
            for q in public
        ):
            raise ValueError("invalid onboarding rubric")
        return PaperRule(questions_sha256=digest(public), criteria=criteria)
    except (KeyError, OSError, ValueError, TypeError) as error:
        raise PaperBindingError("GRADING_UNAVAILABLE", "grading") from error


def bind_tinydb_version(db, app, manifest, fingerprint, version, archive):
    """Called after the authoring service has validated the ZIP and its version."""
    previous = existing_binding(db, version, fingerprint)
    if previous is not None:
        return previous
    try:
        reference = TinyDBReference.model_validate_json(
            archive.read("materials/tinydb-binding.json")
        )
    except (KeyError, ValidationError) as error:
        raise PaperBindingError("MATERIAL_MISMATCH", "binding.manifest") from error

    key = TINYDB_STAGES[manifest.kind]
    review = key == "tinydb-review"
    profile = "tinydb-pilot-v1/review" if review else "tinydb-pilot-v1/onboarding"
    require_match(reference.grading_profile == profile, "grading.profile")
    definition = getattr(app.state, "datasette_definition", None)
    stage = (
        next((s for s in definition.stages if s.key == key), None)
        if definition
        else None
    )
    if (
        not stage
        or stage.submission_kind != "text"
        or not app.state.stage_resources
        or tuple((p.key, p.capabilities) for p in stage.phases) != PHASES[key]
    ):
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace")
    try:
        release = json.loads((ROOT / "package-manifest-v1.json").read_bytes())
        commit = release["source_commit"]
        allowed = repository_files(release, "03-review" if review else "01-explore")
        spec = app.state.stage_resources.specs[stage.resource_ref]
        if (
            release["package_id"] != "tinydb-pilot-v1"
            or spec.task_version != stage.task_version
            or not allowed
            or set(spec.files) != set(allowed)
            or spec.file_sha256 != allowed
            or spec.writable
        ):
            raise ValueError("inconsistent read-only source manifest")
        require_match(
            manifest.repository.strip().casefold() in {"tinydb", "msiemens/tinydb"},
            "source.repository",
        )
        require_match(manifest.source_version == commit, "source.commit")
        require_match(reference.file_sha256 == allowed, "workspace.files")
        reading, questions = _public_materials(archive, release, review)
        published = app.state.exam_flow.questions.published_questions(
            stage.task_version, stage.phases[1].question_ref
        )
        if published != questions:
            raise ValueError("active questions differ from published questions")
    except PaperBindingError:
        raise
    except (KeyError, OSError, ValueError, AttributeError, TypeError) as error:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace") from error

    public = [q.model_dump(mode="json") for q in questions]
    return save_binding(
        db,
        app,
        stage,
        spec,
        _marking(release, public, review),
        {
            stage.phases[0].key: [reading.model_dump(mode="json")],
            stage.phases[1].key: public,
        },
        metadata={
            "question_version_id": version,
            "title": manifest.title,
            "kind": manifest.kind,
            "repository_id": "msiemens/tinydb",
            "source_commit": commit,
        },
        fingerprint=fingerprint,
    )
