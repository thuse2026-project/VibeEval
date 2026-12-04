"""Local joint-testing fixture. Uses an isolated, migrated PostgreSQL database."""

import os
from typing import Literal

from exam_flow_support import Questions, Resources, definition
from fastapi import Depends
from test_examiner_papers import SampleBank

from app.admin.accounts import hash_password
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.session import get_session_factory
from app.exam_flow import ExamFlowService, PostgresFlowStore
from app.exams.postgres import PostgresEntryStore
from app.main import create_app


def preview():
    factory = get_session_factory()
    bank = SampleBank()
    app = create_app(
        accounts={
            "author": {
                "name": "联调考官",
                "password_hash": hash_password(os.environ["PAPER_PREVIEW_PASSWORD"]),
            }
        },
        entry_store=PostgresEntryStore(factory),
        exam_flow=ExamFlowService(PostgresFlowStore(factory), Questions(), Resources()),
        agent_enabled=False,
        question_bank=bank,
    )
    app.state.examiner_exam_definition = definition()

    @app.get(
        "/api/v1/admin/r2/questions", dependencies=[Depends(require_browser_header)]
    )
    def questions(scope: Literal["public", "mine"], examiner=Depends(current_session)):
        versions = ["B", "C"] if scope == "public" else ["A"]
        with factory() as db:
            visible = bank.resolve_versions(db, examiner.username, versions)
        return {
            "items": [
                {
                    "question_id": version,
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
                for version, stage in visible.items()
                if stage is not None
            ]
        }

    return app
