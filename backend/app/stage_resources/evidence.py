"""Trusted recorder handoff. Writers use the stage lock before appending facts."""

from typing import Literal

from pydantic import Field, JsonValue
from sqlalchemy import BigInteger, cast, func, select

from app.db.models import StageEvidence
from app.exam_flow.types import Contract, FlowError, Identifier


class EvidenceItem(Contract):
    id: Identifier
    kind: Literal["message", "approval", "edit", "test_run", "terminal", "command"]
    actor: Literal["candidate", "agent", "system"]
    at: int = Field(strict=True, ge=0)
    data: dict[str, JsonValue]


def head(db, phase_id):
    return (
        db.scalar(
            select(func.max(StageEvidence.sequence)).where(
                StageEvidence.phase_id == phase_id
            )
        )
        or 0
    )


def append(db, phase_id, item):
    item = EvidenceItem.model_validate(item)
    payload = item.model_dump(mode="json")
    previous = db.scalar(
        select(StageEvidence).where(
            StageEvidence.phase_id == phase_id, StageEvidence.event_id == item.id
        )
    )
    if previous is not None:
        if previous.payload != payload:
            raise FlowError("EVIDENCE_ID_CONFLICT")
        return previous.sequence
    sequence = head(db, phase_id) + 1
    db.add(
        StageEvidence(
            phase_id=phase_id, sequence=sequence, event_id=item.id, payload=payload
        )
    )
    return sequence


def page(db, cutoff, *, after=0, limit=50):
    if (
        type(limit) is not int
        or not 1 <= limit <= 100
        or not 0 <= after <= cutoff.sequence
    ):
        raise FlowError("EVIDENCE_CURSOR_INVALID", 422)
    rows = db.scalars(
        select(StageEvidence)
        .where(
            StageEvidence.phase_id == cutoff.coding_phase_id,
            StageEvidence.sequence > after,
            StageEvidence.sequence <= cutoff.sequence,
        )
        .order_by(StageEvidence.sequence)
        .limit(limit)
    ).all()
    if len(rows) != min(limit, cutoff.sequence - after) or any(
        row.sequence != after + i for i, row in enumerate(rows, 1)
    ):
        raise FlowError("EVIDENCE_UNAVAILABLE", 503)
    return [row.payload for row in rows], (
        rows[-1].sequence if after + len(rows) < cutoff.sequence else None
    )


def frozen_events(cutoff):
    return (
        StageEvidence.phase_id == cutoff.coding_phase_id,
        StageEvidence.sequence <= cutoff.sequence,
    )


def timeline_page(db, cutoff, *, after=0, limit=50, event_id=None):
    order = (
        cast(StageEvidence.payload["at"].astext, BigInteger),
        StageEvidence.sequence,
    )
    scope = frozen_events(cutoff)
    if event_id:
        ranked = (
            select(
                StageEvidence.event_id,
                func.row_number().over(order_by=order).label("position"),
            )
            .where(*scope)
            .subquery()
        )
        position = db.scalar(
            select(ranked.c.position).where(ranked.c.event_id == event_id)
        )
        if position is None:
            raise FlowError("EVIDENCE_EVENT_NOT_FOUND", 404)
        after = max(0, position - 6)
    if not 1 <= limit <= 100 or not 0 <= after <= cutoff.sequence:
        raise FlowError("EVIDENCE_CURSOR_INVALID", 422)
    rows = db.execute(
        select(StageEvidence.payload, func.count().over())
        .where(*scope)
        .order_by(*order)
        .offset(after)
        .limit(limit)
    ).all()
    if len(rows) != min(limit, cutoff.sequence - after) or (
        rows and rows[0][1] != cutoff.sequence
    ):
        raise FlowError("EVIDENCE_UNAVAILABLE", 503)
    end = after + len(rows)
    return [payload for payload, _ in rows], end if end < cutoff.sequence else None


def related_approvals_and_operations(db, cutoff, items):
    operation = StageEvidence.payload["data"]["operation_id"].astext
    kind = StageEvidence.payload["kind"].astext
    related_kinds = {"approval", "edit", "command"}
    relevant = [
        item
        for item in items
        if item["kind"] in related_kinds and item["data"].get("operation_id")
    ]
    if not relevant:
        return {}
    rows = db.execute(
        select(
            StageEvidence.event_id,
            kind,
            operation,
            StageEvidence.payload["data"]["status"].astext,
        )
        .where(
            *frozen_events(cutoff),
            operation.in_({item["data"]["operation_id"] for item in relevant}),
            kind.in_(related_kinds),
        )
        .order_by(StageEvidence.sequence)
    ).all()
    return {
        item["id"]: [
            {"id": event_id, "kind": event_kind, "status": status}
            for event_id, event_kind, operation_id, status in rows
            if item["data"]["operation_id"] == operation_id
            and (item["kind"] == "approval") != (event_kind == "approval")
        ]
        for item in relevant
    }
