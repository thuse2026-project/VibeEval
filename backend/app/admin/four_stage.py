"""Examiner-only four-stage marking and atomic publication of the four results."""

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.admin.router import current_session
from app.admin.stage_evaluation import context
from app.core.security import require_browser_header
from app.db.models import (
    ExamFlowAttempt,
    ExamGradePublication,
    StageGradingJob,
)
from app.exam_flow.types import EvidenceCutoff, digest
from app.grading import stage_jobs
from app.grading.four_rules import material
from app.grading.four_worker import propose, propose_process, unavailable_retry_after
from app.stage_resources.evidence import (
    page,
    related_approvals_and_operations,
    timeline_page,
)

router = APIRouter(
    prefix="/api/v1/admin/r2/submissions/{sid}/four-stage",
    dependencies=[Depends(current_session), Depends(require_browser_header)],
)
STAGES = [
    "tinydb-understanding",
    "tinydb-review",
    "column-statistics",
    "facet-pagination",
]

PROCESS_TOTAL = {
    "key": "process.total",
    "label": "过程分",
    "maximum": 10,
    "answer_id": "",
    "group": "process",
    "evidence_required": True,
}


def fixed_answer_scores(component, rubric):
    proposal = component.get("suggestion") or {}
    if component.get("status") != "suggested" or proposal.get("review_note"):
        return None
    scores = {
        f"{q['question_id']}.{m['criterion_id']}": m["score"]
        for q in proposal.get("questions", [])
        for m in q["marks"]
    }
    expected = {c["key"]: c["maximum"] for c in rubric if c["group"] == "answers"}
    if scores.keys() != expected.keys() or any(
        v is None or not 0 <= v <= expected[k] for k, v in scores.items()
    ):
        return None
    return scores


def answer_review_plan(component, rubric):
    """Return the sealed AI marks, with None for items requiring an examiner."""
    if (
        component.get("status") != "needs_review"
        or unavailable_retry_after(component) is not None
    ):
        return None
    expected = {c["key"]: c["maximum"] for c in rubric if c["group"] == "answers"}
    unresolved = dict.fromkeys(expected)
    proposal = component.get("suggestion") or {}
    attempts = component.get("attempts") or []
    if component.get("reason") == "GRADING_BINDING_CHANGED" or (
        attempts and attempts[-1].get("failure")
    ):
        return unresolved
    marks = {}
    for question in proposal.get("questions", []):
        for mark in question["marks"]:
            key = f"{question['question_id']}.{mark['criterion_id']}"
            score = mark["score"]
            if (
                key not in expected
                or key in marks
                or (score is not None and not 0 <= score <= expected[key])
            ):
                return unresolved
            marks[key] = score
    return marks if marks.keys() == expected.keys() else unresolved


def load(request, sid, examiner):
    metadata, exported, resources = context(request, sid, examiner, allow_text=True)
    if metadata["definition"] != "r2-four-stage":
        raise HTTPException(409, "此入口仅适用于四题考试")
    job = stage_jobs.create_job(metadata, exported, resources)
    questions, answers, rubric, interview = material(
        exported["content"], metadata["stage_key"]
    )
    return metadata, exported, resources, job, questions, answers, rubric, interview


def revision(row, rubric):
    return digest({"basis": row.basis, "components": row.components, "rubric": rubric})


def review_criteria(rubric, interview):
    if interview is None:
        return rubric
    return [
        {
            **c,
            "evidence_required": c["group"] == "process"
            or interview.questions[c["answer_id"]][
                c["key"].split(".")[-1]
            ].evidence_required,
        }
        for c in rubric
    ]


def suggested_scores(components, interview):
    if interview:
        score = (components.get("process", {}).get("suggestion") or {}).get("score")
        return {} if score is None else {"process.total": score}
    answers = components["answers"]
    attempts = answers.get("attempts") or []
    if answers.get("reason") == "GRADING_BINDING_CHANGED" or (
        attempts and attempts[-1].get("failure")
    ):
        return {}
    marks = (answers.get("suggestion") or {}).get("marks", [])
    return {
        mark["key"]: mark["score"] for mark in marks if mark.get("score") is not None
    }


def review_reason(reason, scores, previous, suggestions):
    if reason:
        return reason
    old_scores = previous.get("scores", {})
    default = previous.get("reason", "")
    for key, score in scores.items():
        old = old_scores.get(key)
        suggested = suggestions.get(key)
        if old is not None and score != old:
            default = ""
        if (
            score is not None
            and (old is not None or suggested is not None)
            and score not in (old, suggested)
        ):
            raise HTTPException(422, "请填写本次调整分数的原因")
    return default


def exam_state(db, session_id):
    attempt = db.scalar(
        select(ExamFlowAttempt).where(ExamFlowAttempt.session_id == session_id)
    )
    stages = attempt.state_json["stages"]
    published = db.get(ExamGradePublication, session_id)
    rows = []
    for stage in stages:
        sid = (stage.get("receipt") or {}).get("id")
        job = db.get(StageGradingJob, sid) if sid else None
        review = job.components.get("examiner_review") if job else None
        needs_gap_review = (
            review
            and not published
            and job.basis.get("evidence", {}).get("completeness") == "partial"
            and "evidence_refs" not in review
        )
        needs_new_review = (
            review
            and not published
            and stage["definition"]["key"] in STAGES[2:]
            and review.get("policy") != "fixed-answers-process-v1"
        )
        rows.append(
            dict(
                title=stage["definition"]["title"],
                submission_id=sid,
                score=(
                    review["final"]
                    if review and not needs_gap_review and not needs_new_review
                    else None
                ),
                needs_review=bool(
                    needs_gap_review
                    or needs_new_review
                    or (job and job.components.get("process_review"))
                    or (review and review["final"] is None)
                    or (
                        job
                        and job.components.get("answers", {}).get("status")
                        == "needs_review"
                        and not (
                            review
                            and review["final"] is not None
                            and (
                                review.get("reviewed_answers")
                                or review.get("confirm_answer_marks")
                            )
                        )
                    )
                ),
                review_hash=digest(review) if review else None,
            )
        )
    ready = (
        attempt.state_json["status"] == "completed"
        and [s["definition"]["key"] for s in stages] == STAGES
        and all(r["score"] is not None for r in rows)
    )
    return dict(
        stages=rows,
        ready=ready,
        revision=digest(rows),
        publication=published.record if published else None,
    )


@router.post("/materials")
def materials(request: Request, sid: str, examiner=Depends(current_session)):
    meta, exported, resources, _, questions, answers, rubric, interview = load(
        request, sid, examiner
    )
    rubric = review_criteria(rubric, interview)
    with resources.factory() as db:
        job = db.get(StageGradingJob, sid)
        exam = exam_state(db, meta["session_id"])
        return dict(
            metadata=meta,
            questions=questions,
            answers=answers,
            rubric=rubric,
            files=exported.get("files", []),
            basis=job.basis,
            components=job.components,
            suggested_scores=suggested_scores(job.components, interview),
            supports_process_review=interview is not None,
            answer_review_plan=(
                answer_review_plan(job.components["answers"], rubric)
                if interview
                else None
            ),
            fixed_answers=(
                fixed_answer_scores(job.components["answers"], rubric)
                if interview
                else None
            ),
            revision=revision(job, rubric),
            exam=exam,
            retry_unavailable_after=(
                unavailable_retry_after(job.components["answers"])
                if interview
                and not exam["publication"]
                and "examiner_review" not in job.components
                else None
            ),
        )


@router.get("/evidence")
def events(
    request: Request,
    sid: str,
    after: int = Query(0, ge=0),
    event_id: str | None = Query(None, max_length=128),
    examiner=Depends(current_session),
):
    _, exported, resources = context(request, sid, examiner, answer_sheet_only=True)
    cutoff = (exported["content"].get("artifact") or {}).get("evidence")
    if not cutoff:
        raise HTTPException(404, "本题没有冻结编程记录")
    cutoff = EvidenceCutoff.model_validate(cutoff)
    if after > cutoff.sequence:
        raise HTTPException(422, "操作记录页码超出截止点")
    with resources.factory() as db:
        items, cursor = timeline_page(db, cutoff, after=after, event_id=event_id)
        return dict(
            items=items,
            next_cursor=cursor,
            related=related_approvals_and_operations(db, cutoff, items),
            cutoff=cutoff,
            sha256=exported["content"]["artifact"]["sha256"],
        )


class Review(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True
    )
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    scores: dict[str, float | None]
    reviewed_answers: dict[str, float] | None = None
    confirm_answer_marks: bool = False
    evidence_notes: dict[str, Annotated[str, Field(min_length=1, max_length=2000)]] = (
        Field(default_factory=dict)
    )
    evidence_refs: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(default="", max_length=4000)
    gap_reviewed: bool = False


def validate_scores(body, rubric, answers, gap, sources):
    keys = {c["key"] for c in rubric}
    if (
        set(body.scores) != keys
        or (body.evidence_notes.keys() | body.evidence_refs.keys()) - keys
    ):
        raise HTTPException(422, "请按本题分项填写评定")
    if gap and not body.gap_reviewed:
        raise HTTPException(422, "请核对采集缺口及受影响的分项")
    for c in rubric:
        key = c["key"]
        score = body.scores[key]
        manual = key in (body.reviewed_answers or {})
        needs_source = c.get("evidence_required") and (
            score > 0 if manual else gap and score is not None
        )
        if (score is None or (gap and needs_source)) and (
            key not in body.evidence_notes
        ):
            raise HTTPException(422, f"{key} 需填写采用的依据或待复核原因")
        if score is not None and not 0 <= score <= c["maximum"]:
            raise HTTPException(422, f"{key} 分数超出允许范围")
        if needs_source and body.evidence_refs.get(key) not in sources:
            raise HTTPException(422, f"{key} 请选择本题的冻结文件或操作记录作为依据")
        answer = answers.get(c["answer_id"])
        if (
            c["group"] == "answers"
            and score
            and (
                not answer
                or isinstance(answer, str)
                and not answer.strip()
                or isinstance(answer, dict)
                and not answer.get("reports")
            )
        ):
            raise HTTPException(422, "封存答案为空的分项只能记零分")


@router.post("/review")
def review(request: Request, sid: str, body: Review, examiner=Depends(current_session)):
    meta, exported, resources, _, _, answers, rubric, interview = load(
        request, sid, examiner
    )
    rubric = review_criteria(rubric, interview)
    with resources.factory.begin() as db:
        row = db.get(StageGradingJob, sid, with_for_update=True)
        if db.get(ExamGradePublication, meta["session_id"]):
            raise HTTPException(409, "这场成绩已发布")
        if revision(row, rubric) != body.revision:
            raise HTTPException(409, "分项或依据已更新，请刷新后核对")
        base_scores = {}
        reviewed = body.reviewed_answers or {}
        previous = (
            row.components.get("examiner_review")
            or row.components.get("process_review")
            or {}
        )
        if (
            previous.get("reviewed_answers") or previous.get("confirm_answer_marks")
        ) and body.reviewed_answers is None:
            raise HTTPException(409, "请使用支持问答复核的阅卷页面重新核对")
        plan = (
            answer_review_plan(row.components["answers"], rubric) if interview else None
        )
        note_only = plan is not None and None not in plan.values()
        if body.confirm_answer_marks and not note_only:
            raise HTTPException(422, "请逐项复核缺少的问答分数")
        if any(
            (plan is None or key not in plan or plan[key] is not None)
            for key in reviewed
        ):
            raise HTTPException(422, "只能填写当前需人工复核的问答分项")
        if interview:
            base_scores = fixed_answer_scores(row.components["answers"], rubric)
            rubric_to_edit = [
                PROCESS_TOTAL,
                *(c for c in rubric if c["key"] in reviewed),
            ]
            if set(body.scores) != {PROCESS_TOTAL["key"]}:
                raise HTTPException(422, "问答复核分必须按待复核分项提交")
            if (
                plan is not None
                and (not note_only or body.confirm_answer_marks)
                and all(v is not None or k in reviewed for k, v in plan.items())
            ):
                base_scores = {k: v for k, v in plan.items() if v is not None}
        else:
            rubric_to_edit = rubric
        gap = row.basis.get("evidence", {}).get("completeness") == "partial"
        sources = {"file:" + f["path"] for f in exported.get("files", [])}
        evidence = (exported.get("content", {}).get("artifact") or {}).get("evidence")
        if (
            evidence
            and (gap or reviewed)
            and any(ref.startswith("event:") for ref in body.evidence_refs.values())
        ):
            cutoff = EvidenceCutoff.model_validate(evidence)
            after = 0
            while True:
                items, after = page(db, cutoff, after=after)
                sources.update("event:" + item["id"] for item in items)
                if after is None:
                    break
        if set(body.evidence_refs.values()) - sources:
            raise HTTPException(422, "所选依据不在本题冻结材料中")
        submitted = body.model_copy(update={"scores": {**body.scores, **reviewed}})
        validate_scores(submitted, rubric_to_edit, answers, gap, sources)
        objective = row.components.get("objective")
        objective_ready = (
            objective is not None
            and objective.get("status") == "completed"
            and objective.get("score") is not None
        )
        if not interview and objective is not None and not objective_ready:
            raise HTTPException(409, "可信客观评测尚未完成")
        process_only = interview is not None and (
            base_scores is None or not objective_ready
        )
        all_scores = {**(base_scores or {}), **submitted.scores}
        values = list(all_scores.values())
        raw = None
        if not process_only and None not in values:
            raw = round(sum(values) + (objective["score"] if objective else 0), 2)
        cap = objective.get("cap") if objective else None
        result = dict(
            scores=all_scores,
            reason=review_reason(
                body.reason,
                submitted.scores,
                previous,
                suggested_scores(row.components, interview),
            ),
            examiner=examiner.username,
            at=int(time.time()),
            gap_reviewed=body.gap_reviewed,
            evidence_notes=body.evidence_notes,
            evidence_refs=body.evidence_refs,
            basis=digest(row.basis),
            rubric=digest(rubric),
            objective=objective["score"] if objective_ready else None,
            raw=raw,
            cap=cap,
            final=min(raw, cap) if raw is not None and cap is not None else raw,
        )
        if interview:
            result["policy"] = "fixed-answers-process-v1"
        if reviewed:
            result["reviewed_answers"] = reviewed
        if body.confirm_answer_marks:
            result["confirm_answer_marks"] = True
        components = dict(row.components)
        previous = components.pop("process_review", None) or components.pop(
            "examiner_review", None
        )
        history = components.get("review_history", [])
        components["review_history"] = [*history, previous] if previous else history
        components["process_review" if process_only else "examiner_review"] = result
        row.components = components
        return result


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    confirm: Literal[True]


@router.post("/publish")
def publish(
    request: Request, sid: str, body: Confirm, examiner=Depends(current_session)
):
    meta, _, resources = context(request, sid, examiner, answer_sheet_only=True)
    with resources.factory.begin() as db:
        attempt = db.scalar(
            select(ExamFlowAttempt)
            .where(ExamFlowAttempt.session_id == meta["session_id"])
            .with_for_update()
        )
        if attempt.state_json["definition"]["key"] != "r2-four-stage":
            raise HTTPException(409, "此入口仅适用于四题考试")
        ids = [(s.get("receipt") or {}).get("id") for s in attempt.state_json["stages"]]
        db.scalars(
            select(StageGradingJob)
            .where(StageGradingJob.submission_id.in_(ids))
            .order_by(StageGradingJob.submission_id)
            .with_for_update()
        ).all()
        state = exam_state(db, meta["session_id"])
        if not state["ready"] or body.revision != state["revision"]:
            raise HTTPException(409, "需要四题均已评定，且确认的四份成绩仍为当前版本")
        if state["publication"]:
            return state["publication"]
        record = dict(
            revision=state["revision"],
            stages=state["stages"],
            examiner=examiner.username,
            published_at=int(time.time()),
        )
        db.add(ExamGradePublication(session_id=meta["session_id"], record=record))
        return record


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    retry_unavailable_after: int | None = Field(default=None, ge=2)


@router.post("/suggest")
def suggest(
    request: Request,
    sid: str,
    examiner=Depends(current_session),
    body: SuggestRequest | None = None,
):
    return propose(
        load(request, sid, examiner),
        retry_unavailable_after=body.retry_unavailable_after if body else None,
    )


@router.post("/suggest-process")
def suggest_process(request: Request, sid: str, examiner=Depends(current_session)):
    return propose_process(load(request, sid, examiner))
