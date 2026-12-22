"""Run alongside the candidate API. Grade the selected fixed edition and sealed custom papers in this database."""

import argparse
import logging
import time
from types import SimpleNamespace

from sqlalchemy import and_, column, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB

from app.admin import four_stage, stage_evaluation
from app.db.models import (
    ExamFlowAttempt,
    ExamGradePublication,
    StageGradingJob,
    StageWorkspace,
)
from examples.datasette_exam import create_app


def pending_query(version, session_id=None):
    # A custom paper has its own digest and may repeat a question. Select by
    # receipt, never by question ID. Both grading paths recheck the bound rule.
    state = ExamFlowAttempt.state_json
    stages = (
        func.jsonb_array_elements(state["stages"])
        .table_valued(column("value", JSONB), with_ordinality="ordinality")
        .lateral()
    )
    stage = stages.c.value
    receipt = stage["receipt"]
    sid = receipt["id"].astext
    parts = StageGradingJob.components
    objective = and_(
        receipt["kind"].astext == "code",
        parts["objective"]["status"].astext.is_distinct_from("completed"),
    )
    answers = func.coalesce(parts["answers"]["status"].astext, "pending").in_(
        ("pending", "retryable")
    )
    target = state["definition"]["key"].astext == "r2-custom-paper"
    if version:
        target = or_(state["definition"]["version"].astext == version, target)
    query = (
        select(sid, objective, answers)
        .select_from(ExamFlowAttempt)
        .join(stages, true())
        .join(
            StageWorkspace,
            and_(
                StageWorkspace.session_id == ExamFlowAttempt.session_id,
                StageWorkspace.stage_id == stage["id"].astext,
                StageWorkspace.status == "sealed",
            ),
        )
        .outerjoin(StageGradingJob, StageGradingJob.submission_id == sid)
        .outerjoin(
            ExamGradePublication,
            ExamGradePublication.session_id == ExamFlowAttempt.session_id,
        )
        .where(
            target,
            sid.is_not(None),
            ExamGradePublication.session_id.is_(None),
            parts["examiner_review"].is_(None),
            or_(objective, answers),
        )
        .order_by(ExamFlowAttempt.session_id, stages.c.ordinality)
    )

    if session_id is not None:
        query = query.where(ExamFlowAttempt.session_id == session_id)
    return query


def sweep(app, *, session_id=None):
    factory = app.state.stage_resources.factory
    version = getattr(getattr(app.state, "datasette_definition", None), "version", None)
    request = SimpleNamespace(app=app)
    with factory() as db:
        pending = db.execute(pending_query(version, session_id)).all()
    for sid, objective, subjective in pending:
        if objective:
            try:
                stage_evaluation.grade(request, sid, None)
            except Exception as exc:
                logging.warning(
                    "Objective component unavailable for %s (%s)",
                    sid,
                    type(exc).__name__,
                )
        if subjective:
            try:
                four_stage.suggest(request, sid, None)
            except Exception as exc:
                logging.warning(
                    "Subjective component unavailable for %s (%s)",
                    sid,
                    type(exc).__name__,
                )
    return len(pending)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--session-id", help="Limit grading to one admitted exam session"
    )
    args = parser.parse_args()
    app = create_app()
    while True:
        sweep(app, session_id=args.session_id)
        if args.once:
            break
        time.sleep(60)
