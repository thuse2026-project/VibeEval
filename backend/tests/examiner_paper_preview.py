"""Local joint-testing fixture. Uses an isolated, migrated PostgreSQL database."""

import os
import tempfile
from pathlib import Path
from typing import Literal

from exam_flow_support import Questions, definition
from fastapi import Depends
from stage_resource_support import Model, Sandbox, Terminals, spec
from test_examiner_papers import SampleBank

from app.admin.accounts import hash_password
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.session import get_session_factory
from app.exam_flow import ExamFlowService, PostgresFlowStore
from app.exam_flow.types import PhaseDefinition, PublicQuestion, digest
from app.exams.postgres import PostgresEntryStore
from app.grading.paper_rules import AnswerCriterion, PaperRule
from app.llm.config import LLMSettings
from app.main import create_app
from app.stage_resources import StageResources
from app.submissions.storage import SnapshotStore


def marking_questions(version):
    return [
        PublicQuestion(id="q1", title="实现说明", body=f"{version}：说明本题的实现。"),
        PublicQuestion(id="q2", title="验证说明", body=f"{version}：说明验证结果。"),
    ]


class PreviewQuestions(Questions):
    def questions(self, context, reference):
        if reference == "marking-interview-" + context.task_version:
            return marking_questions(context.task_version)
        if reference in {
            f"task-{context.task_version}",
            f"interview-{context.task_version}",
        }:
            item = super().questions(context, reference)[0]
            title = f"业务拓展 {context.task_version}"
            body = (
                f"{title}：在 solution.py 写下本题的实现，然后结束编程。"
                if reference.startswith("task-")
                else f"{title}：请结合已封存的代码说明你做了哪些修改。"
            )
            return [item.model_copy(update={"body": body, "title": title})]
        return super().questions(context, reference)


def preview():
    factory = get_session_factory()
    bank = SampleBank()
    specs = {}
    rules = {}
    for version, stage in list(bank.stages.items()):
        if stage is None:
            continue
        coding = PhaseDefinition(
            key="coding",
            title="编程",
            duration_seconds=1800,
            capabilities={"read_repository", "write_repository"},
            question_ref=f"task-{version}",
        )
        interview = PhaseDefinition(
            key="interview",
            title="独立问答",
            duration_seconds=600,
            capabilities={"read_repository", "read_frozen_code", "edit_answers"},
            question_ref=f"interview-{version}",
        )
        bank.stages[version] = stage.model_copy(update={"phases": (coding, interview)})
        specs[stage.resource_ref] = spec().model_copy(
            update={"task_version": stage.task_version}
        )
        marking_version = version + "-v2"
        questions = marking_questions(stage.task_version)
        rule = PaperRule(
            questions_sha256=digest([q.model_dump(mode="json") for q in questions]),
            objective_sha256=digest(["sample-objective", marking_version]),
            criteria=tuple(
                AnswerCriterion(key="answer", label=q.title, maximum=10, answer_id=q.id)
                for q in questions
            ),
        )
        grading_ref = rule.fingerprint
        rules[marking_version, grading_ref] = rule
        bank.stages[marking_version] = stage.model_copy(
            update={
                "question_version_id": marking_version,
                "grading_ref": grading_ref,
                "phases": (
                    coding,
                    interview.model_copy(
                        update={"question_ref": "marking-interview-" + version}
                    ),
                ),
            }
        )
    snapshots = SnapshotStore(
        Path(tempfile.gettempdir()) / "vibeeval-paper-preview-snapshots"
    )
    resources = StageResources(
        factory,
        specs,
        Sandbox(),
        snapshots=snapshots,
        settings=LLMSettings("https://fixture.invalid", "fixture", "preview"),
        client=Model(),
    )
    app = create_app(
        accounts={
            "author": {
                "name": "联调考官",
                "password_hash": hash_password(os.environ["PAPER_PREVIEW_PASSWORD"]),
            },
            "reader": {
                "name": "第二位联调考官",
                "password_hash": hash_password(os.environ["PAPER_PREVIEW_PASSWORD"]),
            },
        },
        entry_store=PostgresEntryStore(factory),
        exam_flow=ExamFlowService(
            PostgresFlowStore(factory), PreviewQuestions(), resources
        ),
        agent_enabled=False,
        question_bank=bank,
        paper_rules=rules,
    )
    # Keep the fixed template runnable in this opt-in fixture as well.
    fixed = definition()
    for stage in fixed.stages:
        resources.specs[stage.resource_ref] = spec().model_copy(
            update={"task_version": stage.task_version}
        )
    app.state.examiner_exam_definition = fixed
    app.state.stage_terminal_factory = Terminals()

    @app.get(
        "/api/v1/admin/r2/questions", dependencies=[Depends(require_browser_header)]
    )
    def questions(
        scope: Literal["public", "mine"],
        import_status: Literal["ready", "validating", "failed"] | None = None,
        examiner=Depends(current_session),
    ):
        versions = ["B-v2", "C-v2"] if scope == "public" else ["A-v2", "preparing"]
        with factory() as db:
            visible = bank.resolve_versions(db, examiner.username, versions)
        items = []
        for version, stage in visible.items():
            if stage is None:
                item = {
                    "question_id": "preparing",
                    "question_version_id": version,
                    "title": "待准备的业务拓展题",
                    "kind": "feature_extension",
                    "scope": scope,
                    "repository_id": "sample",
                    "source_commit": "4" * 40,
                    "import_status": "validating",
                }
            else:
                item = {
                    "question_id": stage.task_version,
                    "scope": scope,
                    "import_status": "ready",
                    **stage.model_dump(
                        include={
                            "title",
                            "kind",
                            "repository_id",
                            "source_commit",
                            "question_version_id",
                        }
                    ),
                }
            if import_status is None or item["import_status"] == import_status:
                items.append(item)
        return {"items": items}

    return app
