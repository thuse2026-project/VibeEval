"""Bind published Datasette coding tasks inside the question bank's transaction."""

import ast
import hashlib
import json
import os
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import PaperVersionBinding
from app.exam_flow.types import Contract, Identifier, PaperStageDefinition, digest
from app.grading.datasette import load_rule
from app.grading.four_rules import interview_sections
from app.grading.paper_rules import AnswerCriterion, PaperRule
from app.sandbox.runtime import SandboxOperationFailed

DATASETTE_STAGES = {
    "feature_extension": "column-statistics",
    "bug_fix": "facet-pagination",
}


class DatasetteImport(Contract):
    """The bank resolves references to these values after validating the ZIP."""

    model_config = ConfigDict(revalidate_instances="always")
    question_version_id: Identifier
    kind: Literal["feature_extension", "bug_fix"]
    title: str = Field(min_length=1, max_length=200)
    repository_id: str = Field(min_length=1)
    source_commit: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    task_text: str = Field(min_length=1, max_length=50000)
    interview: tuple[str, str]
    files: tuple[str, ...] = Field(min_length=1, max_length=200)
    writable: tuple[str, ...] = Field(max_length=200)
    public_test_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    grading_profile: Identifier


class PaperBindingError(ValueError):
    def __init__(self, code, field):
        super().__init__(f"{code}: {field}")
        self.code, self.field = code, field

    @property
    def failed(self):
        return self.code in {
            "MATERIAL_MISMATCH",
            "VERSION_CONFLICT",
            "GRADING_UNAVAILABLE",
        }


def require_match(condition, field):
    if not condition:
        raise PaperBindingError("MATERIAL_MISMATCH", field)


def _archived_stage(version, stage):
    """A broken archive must never fall through to live release resources."""
    try:
        definition = PaperStageDefinition.model_validate(stage)
    except ValidationError:
        return None
    if (
        definition.question_version_id != version
        or not definition.resource_ref.startswith("paper-resource:")
        or not definition.grading_ref.startswith("paper-rule:")
    ):
        return None
    return definition


def existing_binding(db, version, fingerprint):
    row = db.get(PaperVersionBinding, version)
    if row is None:
        return None
    if row.input_sha256 != fingerprint:
        raise PaperBindingError("VERSION_CONFLICT", "question_version_id")
    stage = _archived_stage(version, row.stage)
    if stage is None:
        raise PaperBindingError("VERSION_CONFLICT", "binding.archive")
    return stage


def resolve_bound_versions(db, visible_ready_ids):
    """Call only after the bank has checked the examiner's visibility and status."""
    result = dict.fromkeys(visible_ready_ids)
    rows = db.execute(
        select(
            PaperVersionBinding.question_version_id, PaperVersionBinding.stage
        ).where(PaperVersionBinding.question_version_id.in_(result))
    )
    for version_id, stage in rows:
        result[version_id] = _archived_stage(version_id, stage)
    return result


def _published_materials(app, key):
    definition = getattr(app.state, "datasette_definition", None)
    resources = app.state.stage_resources
    stage = (
        next((s for s in definition.stages if s.key == key), None)
        if definition
        else None
    )
    if (
        not stage
        or not resources
        or [p.key for p in stage.phases] != ["coding", "interview"]
    ):
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace")
    try:
        spec = resources.specs[stage.resource_ref]
        provider = app.state.exam_flow.questions
        (task,) = provider.published_questions(
            stage.task_version, stage.phases[0].question_ref
        )
        questions = provider.published_questions(
            stage.task_version, stage.phases[1].question_ref
        )
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "workspace") from exc
    if (
        spec.task_version != stage.task_version
        or [q.id for q in questions] != ["q1", "q2"]
        or not all(
            q.body.strip() and q.answer_schema == {"type": "string", "maxLength": 1500}
            for q in questions
        )
    ):
        raise PaperBindingError("RELEASE_UNAVAILABLE", "candidate")
    return stage, spec, task, questions


def _approved_materials(app, key):
    stage, spec, task, questions = _published_materials(app, key)
    try:
        source = json.loads(os.environ["VIBEEVAL_DATASETTE_PAPER_SOURCES"])[
            stage.task_version
        ]
        return (
            stage,
            spec,
            source["repository_id"],
            source["source_commit"],
            task,
            questions,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "source.commit") from exc


def _test_methods(sources):
    return {
        (module, cls.name, method.name)
        for module, text in sources.items()
        for cls in ast.parse(text).body
        if isinstance(cls, ast.ClassDef)
        for method in cls.body
        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _check_facet_cap(objective, public_module):
    core_tests = {
        (c["module"], c["case"], c["method"])
        for c in objective["criteria"]
        if c.get("core")
    }
    expected = {
        (public_module, "FacetPagination", "test_second_page_counts_all_matching_rows"),
        (public_module, "FacetPagination", "test_toggle_restarts_at_first_page"),
    }
    if objective.get("failure_cap") != 50 or core_tests != expected:
        raise ValueError("facet grading must cap either original regression at 50")


def _objective_for(stage_key, spec, task):
    public_module = f"{stage_key}-public.py"
    private_module = f"{stage_key}-private.py"
    if not os.getenv("VIBEEVAL_DATASETTE_GRADING_BUNDLE"):
        raise PaperBindingError("RELEASE_UNAVAILABLE", "grading")
    try:
        objective = load_rule(
            os.environ["VIBEEVAL_DATASETTE_GRADING_BUNDLE"],
            spec.task_version,
            spec.image_ref,
        )
        baseline = objective["baseline"]
        methods = _test_methods(objective["sources"])
        if (
            not objective.get("rule_version")
            or set(baseline) != set(spec.files)
            or set(objective["writable"]) != set(spec.writable)
            or baseline["README.md"].replace("\r\n", "\n")
            != task.body.replace("\r\n", "\n")
            or {"README.md", "tests/test_public.py"}.intersection(spec.writable)
            or not all(
                hashlib.sha256(baseline[p].encode()).hexdigest() == value
                for p, value in spec.file_sha256.items()
            )
            or not all(
                (c["module"], c["case"], c["method"]) in methods
                for c in objective["criteria"]
            )
            or not {public_module, private_module}
            <= {c["module"] for c in objective["criteria"]}
            or baseline["tests/test_public.py"] != objective["sources"][public_module]
        ):
            raise ValueError("inconsistent grading resources")
        if stage_key == "facet-pagination":
            _check_facet_cap(objective, public_module)
    except OSError as exc:
        raise PaperBindingError("RELEASE_UNAVAILABLE", "grading") from exc
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        SyntaxError,
    ) as exc:
        raise PaperBindingError("GRADING_UNAVAILABLE", "grading") from exc
    return objective


def bind_datasette_version(db, app, imported: DatasetteImport) -> PaperStageDefinition:
    """The caller owns visibility, import status, commit and rollback."""
    data = DatasetteImport.model_validate(imported)
    require_match(bool(data.title.strip()) and "\x00" not in data.title, "title")
    version_id = data.question_version_id
    values = data.model_dump(mode="json")
    for field in ("files", "writable"):
        values[field].sort()
    values["task_text"] = data.task_text.replace("\r\n", "\n")
    values["interview"] = [s.replace("\r\n", "\n") for s in data.interview]
    fingerprint = digest(values)

    previous = existing_binding(db, version_id, fingerprint)
    if previous is not None:
        return previous

    stage, spec, repo, commit, task, questions = _approved_materials(
        app, DATASETTE_STAGES[data.kind]
    )
    require_match(data.repository_id == repo, "source.repository")
    require_match(data.source_commit == commit, "source.commit")
    require_match(
        values["task_text"] == task.body.replace("\r\n", "\n"), "candidate.task"
    )
    require_match(
        values["interview"] == [q.body.replace("\r\n", "\n") for q in questions],
        "candidate.interview",
    )
    require_match(values["files"] == sorted(spec.files), "workspace.files")
    require_match(values["writable"] == sorted(spec.writable), "workspace.writable")
    objective = _objective_for(stage.key, spec, task)
    require_match(data.grading_profile == objective["rule_version"], "grading.profile")
    require_match(
        data.public_test_sha256 == objective["modules"][f"{stage.key}-public.py"],
        "candidate.public_test",
    )
    metadata = data.model_dump(
        include={
            "question_version_id",
            "title",
            "kind",
            "repository_id",
            "source_commit",
        }
    )
    return _archive_code(
        db, app, stage, spec, task, questions, objective, metadata, fingerprint
    )


def bind_release(db, app, kind, *, version=None, title=None, package=None):
    """Pin a trusted release snapshot independently of any upstream Git identity."""
    key = DATASETTE_STAGES[kind]
    stage, spec, task, questions = _published_materials(app, key)
    objective = _objective_for(key, spec, task)
    snapshot = "sha256:" + digest(
        {
            path: hashlib.sha256(content.encode()).hexdigest()
            for path, content in objective["baseline"].items()
        }
    )
    if package is not None:
        require_match(package["source"] == snapshot, "source.commit")
        if reference := package.get("reference"):
            require_match(reference.repository_id == "datasette", "source.repository")
            require_match(
                sorted(reference.files) == sorted(spec.files), "workspace.files"
            )
            require_match(
                sorted(reference.writable) == sorted(spec.writable),
                "workspace.writable",
            )
            require_match(
                reference.grading_profile == objective["rule_version"],
                "grading.profile",
            )
        require_match(
            package["task"] == task.body.replace("\r\n", "\n"), "candidate.task"
        )
        require_match(
            package["interview"]
            == tuple(q.body.replace("\r\n", "\n") for q in questions),
            "candidate.interview",
        )
        require_match(
            package["test"] == objective["modules"][key + "-public.py"],
            "candidate.public_test",
        )
    metadata = {
        "kind": kind,
        "repository_id": "datasette",
        "source_commit": snapshot,
        "title": title or stage.title,
    }
    return _archive_code(
        db, app, stage, spec, task, questions, objective, metadata, version=version
    )


def _archive_code(
    db,
    app,
    stage,
    spec,
    task,
    questions,
    objective,
    metadata,
    fingerprint=None,
    *,
    version=None,
):
    answers = [q.model_dump(mode="json") for q in questions]
    marking = PaperRule(
        questions_sha256=digest(answers),
        objective_sha256=objective["fingerprint"],
        criteria=tuple(
            AnswerCriterion(
                key=key,
                label=c["anchor"],
                maximum=c["maximum"],
                evidence_required=c["evidence_required"],
                answer_id=qid,
            )
            for qid, criteria in interview_sections(stage.key, answers).items()
            for key, c in criteria.items()
        ),
    )
    if fingerprint is None:
        fingerprint = digest(
            [
                stage.model_dump(mode="json"),
                spec.model_dump(mode="json"),
                metadata,
                task.model_dump(mode="json"),
                marking.fingerprint,
            ]
        )
        metadata["question_version_id"] = version or "release-" + fingerprint
        previous = existing_binding(db, metadata["question_version_id"], fingerprint)
        if previous is not None:
            return previous
    return save_binding(
        db,
        app,
        stage,
        spec,
        marking,
        {
            stage.phases[0].key: [task.model_dump(mode="json")],
            stage.phases[1].key: answers,
        },
        metadata=metadata,
        fingerprint=fingerprint,
        objective=objective,
        test_profile="datasette_unittest_v1",
    )


def check_image_available(resources, image_ref):
    check_image = getattr(
        getattr(resources, "sandbox", None), "check_paper_image", None
    )
    if not callable(check_image):
        raise PaperBindingError("SANDBOX_UNAVAILABLE", "workspace.image")
    try:
        ready = check_image(image_ref)
    except (SandboxOperationFailed, TimeoutError, OSError) as exc:
        raise PaperBindingError("SANDBOX_UNAVAILABLE", "workspace.image") from exc
    if not ready:
        raise PaperBindingError("SANDBOX_UNAVAILABLE", "workspace.image")


def save_binding(
    db,
    app,
    stage,
    spec,
    marking,
    phase_questions,
    *,
    metadata,
    fingerprint,
    objective=None,
    test_profile=None,
):
    check_image_available(app.state.stage_resources, spec.image_ref)
    public, phases = {}, []
    for phase in stage.phases:
        items = phase_questions[phase.key]
        reference = digest(items)
        public[reference] = items
        phases.append(phase.model_copy(update={"question_ref": reference}))
    spec_json = spec.model_dump(mode="json")
    version_id = metadata["question_version_id"]
    bound = PaperStageDefinition.model_validate(
        {
            **stage.model_dump(),
            "phases": phases,
            **metadata,
            "resource_ref": "paper-resource:" + digest(spec_json),
            "grading_ref": "paper-rule:" + marking.fingerprint,
            "public_test_profile": test_profile,
        }
    )
    db.execute(
        insert(PaperVersionBinding)
        .values(
            question_version_id=version_id,
            input_sha256=fingerprint,
            stage=bound.model_dump(mode="json"),
            spec=spec_json,
            questions=public,
            marking=marking.model_dump(mode="json"),
            objective=objective or {},
        )
        .on_conflict_do_nothing(index_elements=["question_version_id"])
    )
    return existing_binding(db, version_id, fingerprint)
