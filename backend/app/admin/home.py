"""A single examiner's live dashboard. No tokens, transcripts or answer bodies."""

import time
from itertools import chain

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from app.admin import authoring, rooms
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.models import AuthoringItem, AuthoringTask

router = APIRouter(
    prefix="/api/v1/admin/r2",
    dependencies=[Depends(current_session), Depends(require_browser_header)],
)


def recent_tasks(db, account, limit=5):
    updated = func.coalesce(AuthoringItem.updated_at, AuthoringTask.created_at)
    pairs = db.execute(
        select(AuthoringTask, AuthoringItem)
        .outerjoin(AuthoringItem)
        .where(AuthoringTask.creator == account)
        .order_by(updated.desc(), AuthoringTask.task_id, AuthoringItem.item_key)
        .limit(limit)
    ).all()
    stages = authoring.ready_stages(db, [item for _, item in pairs if item])
    rows = []
    for task, item in pairs:
        status = "waiting_upload"
        if item:
            summary = authoring._item_summary(item, stages)
            if summary["selectable"]:
                status = "ready"
            elif item.status == "failed" or summary["binding_status"] == "failed":
                status = "failed"
            else:
                status = "pending"
        rows.append(
            dict(
                task_id=task.task_id,
                item_key=item.item_key if item else None,
                title=item.title if item else None,
                kind=item.kind if item else None,
                status=status,
                updated_at=item.updated_at if item else task.created_at,
            )
        )
    return rows


def room_overview(items):
    """Keep only the dashboard's visible rows in memory, regardless of room count."""
    counts = dict.fromkeys(
        (
            "invited",
            "expired",
            "admitted",
            "in_progress",
            "completed",
            *rooms.GRADING_FILTERS,
        ),
        0,
    )
    queues = {
        status: [] for status in ("needs_review", "awaiting_grade", "awaiting_publish")
    }
    recent = []
    for item in items:
        counts[item["exam_status"]] += 1
        if len(recent) < 5:
            recent.append(item)
        grade = rooms.grade_status(item)
        if grade:
            counts[grade] += 1
            if grade in queues and len(queues[grade]) < 5:
                queues[grade].append({**item, "action": grade})
    return dict(
        counts=counts,
        recent=recent,
        todos=list(chain.from_iterable(queues.values())),
    )


@router.get("/home")
def home(request: Request, examiner=Depends(current_session)):
    with rooms.factory(request)() as db:
        # A publication arriving between two batches belongs to the next refresh.
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        now = int(time.time())
        overview = room_overview(
            rooms.summaries(db, request, rooms.room_query(examiner), now)
        )
        mine = request.app.state.imported_question_bank.list_versions(
            db, examiner.username, "mine", None
        )
        return authoring.response(
            {
                **overview,
                "as_of": now,
                "meta": rooms.room_meta(request),
                "tasks": recent_tasks(db, examiner.username),
                "bank": {
                    "mine": len(mine),
                    "ready": sum(i["import_status"] == "ready" for i in mine),
                },
            }
        )
