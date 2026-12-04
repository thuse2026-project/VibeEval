"""Resolve the published TinyDB repository-understanding exercise and its text rubric."""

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
from app.exam_flow.tinydb_materials import repository_files, understanding_questions
from app.exam_flow.types import Contract, PublicQuestion, digest
from app.grading.four_rules import ROOT, onboarding_criteria
from app.grading.paper_rules import AnswerCriterion, PaperRule


class TinyDBReference(Contract):
    grading_profile: Literal["tinydb-pilot-v1/onboarding"]
    file_sha256: dict[str, str]


def bind_understanding(db, app, manifest, fingerprint, version, archive):
    """Called after the authoring service has validated the ZIP and its version."""
    previous = existing_binding(db, version, fingerprint)
    if previous is not None:
        return previous
    try:
        reference = TinyDBReference.model_validate_json(
            archive.read("materials/tinydb-binding.json")
        )
        task = archive.read("materials/START.md").replace(b"\r\n", b"\n")
        answers = archive.read("materials/QUESTIONS.md").replace(b"\r\n", b"\n")
    except KeyError as error:
        raise PaperBindingError("MATERIAL_MISMATCH", str(error.args[0])) from error
    except ValidationError as error:
        raise PaperBindingError("MATERIAL_MISMATCH", "binding.manifest") from error
    definition = getattr(app.state, "datasette_definition", None)
    stage = (
        next((s for s in definition.stages if s.key == "tinydb-understanding"), None)
        if definition
        else None
    )
    if (
        not stage
        or stage.submission_kind != "text"
        or not app.state.stage_resources
        or [p.key for p in stage.phases] != ["explore", "answer"]
        or stage.phases[0].capabilities
        != {"read_repository", "read_notes", "edit_notes", "use_agent"}
        or stage.phases[1].capabilities
        != {"read_repository", "read_notes", "edit_answers"}
    ):
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace")
    try:
        release = json.loads((ROOT / "package-manifest-v1.json").read_bytes())
        commit = release["source_commit"]
        approved = release["files"]
        allowed = repository_files(release, "01-explore")
        spec = app.state.stage_resources.specs[stage.resource_ref]
        published = app.state.exam_flow.questions.published_questions(
            stage.task_version, stage.phases[1].question_ref
        )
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
        require_match(
            hashlib.sha256(task).hexdigest() == approved["01-explore/START.md"],
            "candidate.task",
        )
        require_match(
            hashlib.sha256(answers).hexdigest() == approved["02-answer/QUESTIONS.md"],
            "candidate.questions",
        )
        questions = understanding_questions(answers.decode("utf-8"))
        if published != questions:
            raise ValueError("active questions differ from published questions")
    except PaperBindingError:
        raise
    except (KeyError, OSError, ValueError, AttributeError, TypeError) as error:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace") from error

    public = [q.model_dump(mode="json") for q in questions]
    try:
        rules = json.loads((ROOT / "rubric-v1.json").read_bytes())
        criteria = tuple(
            AnswerCriterion(key=k, label=label, maximum=points, answer_id=qid)
            for k, label, points, qid in onboarding_criteria(rules)
        )
        if (
            rules["package_id"] != release["package_id"]
            or rules["source_commit"] != commit
            or len({c.key for c in criteria}) != len(criteria)
            or {c.answer_id for c in criteria} != {q.id for q in questions}
            or any(
                sum(c.maximum for c in criteria if c.answer_id == q.id) != 20
                for q in questions
            )
        ):
            raise ValueError("invalid onboarding rubric")
        marking = PaperRule(questions_sha256=digest(public), criteria=criteria)
    except (KeyError, OSError, ValueError, TypeError) as error:
        raise PaperBindingError("GRADING_UNAVAILABLE", "grading") from error
    # The published introduction precedes the offline Cursor instructions.
    intro = "\n\n".join(task.decode("utf-8").split("\n\n")[1:3])
    reading = PublicQuestion(id="explore", title="仓库探索", body=intro)
    return save_binding(
        db,
        app,
        stage,
        spec,
        marking,
        {"explore": [reading.model_dump(mode="json")], "answer": public},
        metadata={
            "question_version_id": version,
            "title": manifest.title,
            "kind": manifest.kind,
            "repository_id": "msiemens/tinydb",
            "source_commit": commit,
        },
        fingerprint=fingerprint,
    )
