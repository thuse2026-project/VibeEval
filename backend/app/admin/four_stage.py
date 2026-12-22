"""Examiner marking and atomic publication for fixed and custom papers."""

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.admin.router import current_session
from app.admin.stage_evaluation import context, sealed_file_changes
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
from app.grading.paper_rules import bound_rule, lookup_rule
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


def process_for_examiner(component):
    """Project claim-level citations into the fields used by existing examiner bundles."""
    suggestion = component.get("suggestion") or {}
    if "claims" not in suggestion:
        return component
    claims = suggestion["claims"]
    ids = dict.fromkeys(
        ref["event_id"] for claim in claims for ref in claim["evidence"]
    )
    reason = "\n".join(
        filter(
            None, [*(claim["text"] for claim in claims), suggestion.get("review_note")]
        )
    )
    return {
        **component,
        "suggestion": {
            **suggestion,
            "reason": reason,
            "evidence": [{"event_id": event_id} for event_id in ids],
        },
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


def load(request, sid, examiner):
    metadata, exported, resources = context(request, sid, examiner, allow_text=True)
    if metadata["definition"] == "r2-custom-paper":
        rule = bound_rule(request, metadata)
        questions, answers, rubric, interview = rule.material(
            exported["content"], metadata["kind"] == "code"
        )
        metadata["objective_sha256"] = rule.objective_sha256
        metadata["marking_rule_hash"] = rule.fingerprint
    elif metadata["definition"] == "r2-four-stage":
        questions, answers, rubric, interview = material(
            exported["content"], metadata["stage_key"]
        )
    else:
        raise HTTPException(409, "此考试未配置逐题评阅")
    job = stage_jobs.create_job(metadata, exported, resources)
    return metadata, exported, resources, job, questions, answers, rubric, interview


def revision(row, rubric, marking_rule_hash=None):
    inputs = {"basis": row.basis, "components": row.components, "rubric": rubric}
    if marking_rule_hash is not None:
        inputs["marking_rule_hash"] = marking_rule_hash
    return digest(inputs)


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


def score_inputs(job):
    return digest(
        {key: job.components.get(key) for key in ("objective", "answers", "process")}
    )


def exam_state(db, session_id, paper_rules=None):
    published = db.get(ExamGradePublication, session_id)
    if published:
        return {**published.record, "ready": True, "publication": published.record}
    attempt = db.scalar(
        select(ExamFlowAttempt).where(ExamFlowAttempt.session_id == session_id)
    )
    return current_grading(
        attempt,
        lambda sid: db.get(StageGradingJob, sid),
        lambda definition: lookup_rule(db, paper_rules or {}, definition),
    )


def current_grading(attempt, job_for, rule_for):
    """Use the same review, basis and policy checks for a page of rooms and for one exam."""
    stages = attempt.state_json["stages"]
    custom = attempt.state_json.get("definition", {}).get("key") == "r2-custom-paper"
    rows = []
    for stage in stages:
        sid = (stage.get("receipt") or {}).get("id")
        job = job_for(sid) if sid else None
        review = job.components.get("examiner_review") if job else None
        binding_changed = False
        if custom and review:
            definition = stage["definition"]
            rule = rule_for(definition)
            binding_changed = (
                rule is None
                or review.get("marking_rule_hash") != rule.fingerprint
                or job.basis.get("question_version_id")
                != definition["question_version_id"]
                or job.basis.get("grading_ref") != definition["grading_ref"]
                or job.basis.get("task_version") != definition["task_version"]
                or job.basis.get("definition_version")
                != attempt.state_json["definition"]["version"]
                or job.basis.get("stage_id") != stage["id"]
                or job.basis.get("content_sha256") != stage["receipt"]["content_sha256"]
                or review.get("basis") != digest(job.basis)
                or review.get("components_hash") != score_inputs(job)
            )
        needs_gap_review = (
            review
            and job.basis.get("evidence", {}).get("completeness") == "partial"
            and "evidence_refs" not in review
        )
        needs_new_review = (
            review
            and (
                stage["definition"]["key"] in STAGES[2:]
                or custom
                and stage["definition"]["submission_kind"] == "code"
            )
            and review.get("policy") != "fixed-answers-process-v1"
        )
        rows.append(
            dict(
                title=stage["definition"]["title"],
                submission_id=sid,
                score=(
                    review["final"]
                    if review
                    and not binding_changed
                    and not needs_gap_review
                    and not needs_new_review
                    else None
                ),
                needs_review=bool(
                    binding_changed
                    or needs_gap_review
                    or needs_new_review
                    or (review and review["final"] is None)
                    or (
                        job
                        and job.components.get("answers", {}).get("status")
                        == "needs_review"
                    )
                ),
                review_hash=digest(review) if review else None,
            )
        )
    ready = (
        attempt.state_json["status"] == "completed"
        and bool(stages)
        and (custom or [s["definition"]["key"] for s in stages] == STAGES)
        and all(r["score"] is not None for r in rows)
    )
    return dict(
        total=round(sum(r["score"] for r in rows), 2) if ready else None,
        stages=rows,
        ready=ready,
        revision=digest(rows),
        publication=None,
    )


@router.post("/materials")
def materials(request: Request, sid: str, examiner=Depends(current_session)):
    meta, exported, resources, _, questions, answers, rubric, interview = load(
        request, sid, examiner
    )
    rubric = review_criteria(rubric, interview)
    with resources.factory() as db:
        job = db.get(StageGradingJob, sid)
        exam = exam_state(
            db,
            meta["session_id"],
            getattr(request.app.state, "paper_rules", None),
        )
        return dict(
            metadata=meta,
            questions=questions,
            # Retain the actual task the candidate saw before the graded questions.
            # These prompts have no answers or rubric of their own.
            task_prompts=[
                {
                    "title": item["title"],
                    "body": item["body"],
                    "phase": phase["definition"]["title"],
                }
                for phase in exported["content"].get("phases", [])
                if "edit_answers" not in phase["definition"]["capabilities"]
                for item in phase.get("questions") or []
            ],
            file_changes=sealed_file_changes(db, meta, exported.get("files", [])),
            answers=answers,
            rubric=rubric,
            files=exported.get("files", []),
            basis=job.basis,
            components=(
                {
                    **job.components,
                    "process": process_for_examiner(job.components["process"]),
                }
                if "process" in job.components
                else job.components
            ),
            fixed_answers=(
                fixed_answer_scores(job.components["answers"], rubric)
                if interview
                else None
            ),
            revision=revision(job, rubric, meta.get("marking_rule_hash")),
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
    evidence_notes: dict[str, Annotated[str, Field(min_length=1, max_length=2000)]] = (
        Field(default_factory=dict)
    )
    evidence_refs: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(min_length=1, max_length=4000)
    gap_reviewed: bool = False
    process_only: bool = False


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
        if (score is None or (gap and c.get("evidence_required"))) and (
            key not in body.evidence_notes
        ):
            raise HTTPException(422, f"{key} 需填写采用的依据或待复核原因")
        if score is not None and not 0 <= score <= c["maximum"]:
            raise HTTPException(422, f"{key} 分数超出允许范围")
        if (
            gap
            and c.get("evidence_required")
            and score is not None
            and body.evidence_refs.get(key) not in sources
        ):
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
        if revision(row, rubric, meta.get("marking_rule_hash")) != body.revision:
            raise HTTPException(409, "分项或依据已更新，请刷新后核对")
        base_scores = {}
        if body.process_only:
            if not interview or "examiner_review" in row.components:
                raise HTTPException(409, "仅未评定的编程题可暂存过程分")
        elif interview:
            base_scores = fixed_answer_scores(row.components["answers"], rubric)
            if base_scores is None:
                raise HTTPException(409, "AI 问答分尚未通过校验")
        rubric_to_edit = [PROCESS_TOTAL] if interview else rubric
        gap = row.basis.get("evidence", {}).get("completeness") == "partial"
        sources = {"file:" + f["path"] for f in exported.get("files", [])}
        if gap and any(ref.startswith("event:") for ref in body.evidence_refs.values()):
            cutoff = EvidenceCutoff.model_validate(
                exported["content"]["artifact"]["evidence"]
            )
            after = 0
            while True:
                items, after = page(db, cutoff, after=after)
                sources.update("event:" + item["id"] for item in items)
                if after is None:
                    break
        if set(body.evidence_refs.values()) - sources:
            raise HTTPException(422, "所选依据不在本题冻结材料中")
        validate_scores(body, rubric_to_edit, answers, gap, sources)
        # A process draft never consumes automated scores or blocks the worker.
        # Keep the same evidence, ownership, revision and publication checks.
        if body.process_only:
            draft = dict(
                **body.model_dump(exclude={"revision"}),
                examiner=examiner.username,
                at=int(time.time()),
                raw=None,
                final=None,
            )
            row.components = {**row.components, "process_review": draft}
            return draft
        objective = row.components.get("objective")
        if (interview and objective is None) or (
            objective is not None
            and (
                objective.get("status") != "completed" or objective.get("score") is None
            )
        ):
            raise HTTPException(409, "可信客观评测尚未完成")
        if (
            interview
            and meta.get("definition") == "r2-custom-paper"
            and (
                objective.get("rule_sha256") != meta["objective_sha256"]
                or objective.get("snapshot_sha256") != row.basis.get("code_sha256")
                or objective.get("submission_id") != sid
            )
        ):
            raise HTTPException(409, "客观分与本题封存代码或评分规则不一致")
        all_scores = {**base_scores, **body.scores}
        values = list(all_scores.values())
        raw = None
        if None not in values:
            raw = round(sum(values) + (objective["score"] if objective else 0), 2)
        cap = objective.get("cap") if objective else None
        result = dict(
            scores=all_scores,
            reason=body.reason,
            examiner=examiner.username,
            at=int(time.time()),
            gap_reviewed=body.gap_reviewed,
            evidence_notes=body.evidence_notes,
            evidence_refs=body.evidence_refs,
            basis=digest(row.basis),
            rubric=digest(rubric),
            objective=objective["score"] if objective else None,
            raw=raw,
            cap=cap,
            final=min(raw, cap) if raw is not None and cap is not None else raw,
        )
        if meta.get("definition") == "r2-custom-paper":
            result["components_hash"] = score_inputs(row)
            result["marking_rule_hash"] = meta["marking_rule_hash"]
        if interview:
            result["policy"] = "fixed-answers-process-v1"
        components = dict(row.components)
        components.pop("process_review", None)
        previous = components.get("examiner_review")
        history = components.get("review_history", [])
        row.components = {
            **components,
            "examiner_review": result,
            "review_history": [*history, previous] if previous else history,
        }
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
        if attempt.state_json["definition"]["key"] not in (
            "r2-four-stage",
            "r2-custom-paper",
        ):
            raise HTTPException(409, "此考试未配置整场发布")
        ids = [(s.get("receipt") or {}).get("id") for s in attempt.state_json["stages"]]
        db.scalars(
            select(StageGradingJob)
            .where(StageGradingJob.submission_id.in_(ids))
            .order_by(StageGradingJob.submission_id)
            .with_for_update()
        ).all()
        state = exam_state(
            db,
            meta["session_id"],
            getattr(request.app.state, "paper_rules", None),
        )
        if not state["ready"] or body.revision != state["revision"]:
            raise HTTPException(409, "请逐题完成评定，并刷新核对本场最新成绩")
        if state["publication"]:
            return state["publication"]
        record = dict(
            revision=state["revision"],
            stages=state["stages"],
            total=state["total"],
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
    return process_for_examiner(propose_process(load(request, sid, examiner)))
