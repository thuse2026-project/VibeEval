"""Transactions shared by the HTTP API and the authoring worker.

All writers lock the owning task before a draft, run or event. Never hold
these locks while calling a model, building a workspace or running an exam.
"""

import os
import re
import time
from copy import deepcopy
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import func, or_, select

from app.admin.authoring import owned_task
from app.authoring import (
    brief,
    catalog,
    certificate,
    constraints,
    metering,
    native,
    preflight,
    pricing,
    sources,
)
from app.authoring.draft import KIND_NAMES, Draft, Strict, apply_coding_rules
from app.authoring.opencode import MODELS, effort_suffix
from app.authoring.skill import skill_digest
from app.db.models import (
    AuthoringDraft,
    AuthoringEvent,
    AuthoringItem,
    AuthoringProof,
    AuthoringRevision,
    AuthoringRun,
    AuthoringSource,
)
from app.exam_flow.types import QuestionKind, digest
from app.grading.python_scenarios import PUBLIC_PATH

RequestKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{7,79}$")]
SourceId = Annotated[str, Field(pattern=r"^src_[a-f0-9]{32}$")]
Message = Annotated[str, Field(min_length=1, max_length=6000, pattern=r"\S")]
Path = Annotated[str, Field(min_length=1, max_length=240)]
ACTIVE = ("queued", "running")
MAX_REPAIRS = 3
CORRECTABLE = {
    "CONTROLS",
    "MATERIALS",
    "PACKAGE",
    "EVIDENCE_REQUIRED",
    "REFERENCE_CHANGED",
}


def enabled():
    return os.getenv("VIBEEVAL_ONLINE_AUTHORING") == "1"


def releases_enabled(kind):
    channel = "CODE" if kind in ("bug_fix", "feature_extension") else "TEXT"
    return enabled() and os.getenv(f"VIBEEVAL_AUTHORING_{channel}_RELEASE") == "1"


def check(ok, message, status=409):
    if not ok:
        raise HTTPException(status, message)


class Selection(Strict):
    source_id: SourceId
    files: list[Path] = Field(min_length=1, max_length=200)
    writable: list[Path] = Field(default_factory=list, max_length=30)
    consent: Literal[True]
    reference_id: SourceId | None = None


class Choice(Strict):
    model: str = Field(min_length=1, max_length=64)
    effort: str = Field(min_length=1, max_length=12)
    allow_aihubmix: bool = False


class ModelChange(Strict):
    revision: int = Field(ge=1)
    model_version: int = Field(ge=0)
    choice: Choice


class NewDraft(Strict):
    choice: Choice | None = None
    request_key: RequestKey
    goal: Message
    kind: QuestionKind | Literal["auto"] = "auto"
    selection: Selection | None = None
    from_item: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


# Newlines and indentation are part of the approved bytes, even on the
# last line. Strict strips user-facing text by default.
Code = Annotated[str, StringConstraints(strip_whitespace=False)]


class Change(Strict):
    model_version: int | None = Field(None, ge=0)
    choice: Choice | None = None
    request_key: RequestKey
    revision: int = Field(ge=1)
    goal: Message | None = None
    kind: QuestionKind | Literal["auto"] | None = None
    selection: Selection | None = None
    document: Draft | None = None
    variants: dict[str, dict[Path, Code]] | None = None
    restore: int | None = Field(None, ge=1)
    transfer: Literal["local", "online"] | None = None

    @model_validator(mode="after")
    def single(self):
        groups = (
            self.goal is not None
            or self.kind is not None
            or self.selection is not None,
            self.document is not None or self.variants is not None,
            self.restore is not None,
            self.transfer is not None,
        )
        if self.choice and not self.selection:
            raise ValueError("请在选择源码时确认模型")
        if sum(groups) != 1:
            raise ValueError("一次只能修改一组材料")
        return self


class Action(Strict):
    model_version: int | None = Field(None, ge=0)
    request_key: RequestKey
    revision: int = Field(ge=1)
    message: str = Field(default="", max_length=6000)
    action: Literal["plan", "draft", "validate", "release", "discuss"]
    discussion_id: str | None = Field(None, pattern=r"^job_[0-9a-f]{32}$")
    decision_id: str | None = Field(None, pattern="^[0-9a-f]{64}$")
    proof_hash: str | None = Field(None, pattern="^[0-9a-f]{64}$")
    trial_risk_hash: str | None = Field(None, pattern="^[0-9a-f]{64}$")
    trial_preview_hash: str | None = Field(None, pattern="^[0-9a-f]{64}$")
    trial_only: bool = False
    confirm: bool = False
    auto_repair: bool = False
    require_checks: bool = False
    resume_id: str | None = Field(None, pattern=r"^job_[0-9a-f]{32}$")
    question: int | None = Field(None, ge=1, le=5)
    review_scope: list[Annotated[int, Field(ge=1, le=5)]] | None = Field(
        None, min_length=1, max_length=5
    )


def source_for(db, owner, sid):
    row = db.scalar(
        select(AuthoringSource).where(
            AuthoringSource.id == sid, AuthoringSource.creator == owner
        )
    )
    check(row is not None, "找不到当前账号的指定源码", 404)
    return row


def scope_for(db, owner, selection, kind):
    source = source_for(db, owner, selection.source_id)
    files = sources.selected(source, selection.files)
    writable = sorted(selection.writable)
    check(
        len(writable) == len(set(writable)) and set(writable) <= files.keys(),
        "可编辑文件必须来自已选快照",
        422,
    )
    if kind in ("feature_extension", "bug_fix"):
        check(
            (writable or not any(preflight.editable(p) for p in files))
            and all(preflight.editable(p) for p in writable),
            "当前编程环境要求选择可编辑的 Python 源文件",
            422,
        )
        check(
            len(files) < 200 and PUBLIC_PATH not in files,
            "请为平台公开测试预留一个文件位置，移除同名 tests/test_public.py",
            422,
        )
    elif kind != "auto":
        check(not writable, "文字题只开放源码读取", 422)
    reference = None
    if selection.reference_id:
        fix = source_for(db, owner, selection.reference_id)
        check(
            kind == "bug_fix"
            and fix.repository == source.repository
            and fix.version != source.version,
            "历史修复对照需要同一仓库的另一个固定版本",
            422,
        )
        check(
            set(writable) <= fix.manifest["files"].keys(),
            "参考版本中缺少可编辑文件",
            422,
        )
        reference = sources.summary(fix)
    return dict(
        **sources.summary(source),
        files=sorted(files),
        writable=writable,
        reference=reference,
        preflight=preflight.assess(kind, files, writable),
        consent_at=int(time.time()),
        selected_hash=digest({p: source.manifest["files"][p] for p in files}),
    )


def fresh(goal, kind, scope):
    return dict(
        probe_protocol=native.CURRENT,
        goal=goal,
        kind=kind,
        scope=scope,
        skill=skill_digest(),
        conversation=[],
        proposal=None,
        decision=None,
        document=None,
        variants={},
        advice=None,
    )


def get_draft(db, task, key):
    draft = db.get(AuthoringDraft, (task, key))
    check(draft is not None, "未找到这道题", 404)
    return draft


def get_snapshot(db, draft, revision=None):
    row = db.get(
        AuthoringRevision, (draft.task_id, draft.item_key, revision or draft.revision)
    )
    check(row is not None, "没有这份历史修订", 404)
    check(
        row.digest == digest(row.snapshot) and (revision or row.digest == draft.digest),
        "修订内容与归档摘要不符",
    )
    return deepcopy(row.snapshot)


def active_run(db, task):
    return db.scalar(
        select(AuthoringRun).where(
            AuthoringRun.task_id == task, AuthoringRun.status.in_(ACTIVE)
        )
    )


def last_event(db, task):
    return (
        db.scalar(
            select(func.max(AuthoringEvent.sequence)).where(
                AuthoringEvent.task_id == task
            )
        )
        or 0
    )


def event(db, task, key, kind, data=None, job=None):
    # All callers already hold a FOR UPDATE lock on AuthoringTask.
    sequence = last_event(db, task) + 1
    db.add(
        AuthoringEvent(
            task_id=task,
            item_key=key,
            sequence=sequence,
            kind=kind,
            data=data or {},
            job_id=job,
            created_at=int(time.time()),
        )
    )
    db.flush()


def revision_request(body):
    # Retain the fingerprints of HTTP requests made before model selection.
    excluded = set()
    if not body.choice:
        excluded.add("choice")
    if getattr(body, "model_version", None) is None:
        excluded.add("model_version")
    return digest(body.model_dump(mode="json", exclude=excluded))


def scope_key(data):
    scope = data.get("scope")
    if scope:
        return digest(
            [
                scope["id"],
                scope["selected_hash"],
                scope.get("reference"),
                scope.get("writable"),
                (data.get("original") or {}).get("checksum"),
            ]
        )


def model_selection(db, draft, data):
    row = db.scalar(
        select(AuthoringEvent)
        .where(
            AuthoringEvent.task_id == draft.task_id,
            AuthoringEvent.item_key == draft.item_key,
            AuthoringEvent.kind == "model",
        )
        .order_by(AuthoringEvent.sequence.desc())
        .limit(1)
    )
    profile = row.data["profile"] if row else catalog.default_profile()
    scope = scope_key(data)
    consent = bool(row and scope and row.data.get("aihubmix_scope") == scope)
    return dict(
        **profile,
        version=row.sequence if row else 0,
        allow_aihubmix=consent,
        available=catalog.permitted(profile),
    )


def select_model(db, draft, data, choice):
    profile = dict(model=choice.model, effort=choice.effort, audit_model=choice.model)
    check(catalog.permitted(profile), "请选择平台支持的模型和思考强度", 422)
    previous = model_selection(db, draft, data)
    scope = scope_key(data)
    consent = previous["allow_aihubmix"] or (
        choice.model == catalog.HELIUM and choice.allow_aihubmix
    )
    if choice.model == catalog.HELIUM and scope:
        check(consent, "请先授权 AIHubMix 和 Google 处理本题材料与对话", 422)
    event(
        db,
        draft.task_id,
        draft.item_key,
        "model",
        dict(profile=profile, aihubmix_scope=scope if consent else None),
    )


def change_model(db, owner, task, key, body):
    owned_task(db, task, owner, lock=True)
    draft = get_draft(db, task, key)
    check(
        draft.revision == body.revision and not active_run(db, task),
        "请等当前操作结束或暂停后再切换模型",
    )
    check(draft.status != "local", "请先切回在线命题")
    data = get_snapshot(db, draft)
    old = model_selection(db, draft, data)
    if old["version"] != body.model_version:
        check(
            (old["model"], old["effort"]) == (body.choice.model, body.choice.effort),
            "模型设置已在其他页面更改，请刷新后再选择",
        )
        return draft
    select_model(db, draft, data, body.choice)
    return draft


def same_request(db, task, body):
    rev = db.scalar(
        select(AuthoringRevision).where(
            AuthoringRevision.task_id == task,
            AuthoringRevision.request_key == body.request_key,
        )
    )
    if rev:
        check(
            rev.request_hash == revision_request(body),
            "请求编号已用于另一项更改",
        )
    return rev


def save_revision(db, draft, snapshot, status, reason, *, body=None, write_key=None):
    check(sources.visible_text(str(snapshot["goal"])), "请先移除任务说明中的凭据", 422)
    draft.revision += 1
    draft.status = status
    draft.digest = digest(snapshot)
    draft.kind = snapshot["kind"]
    draft.source_id = (snapshot["scope"] or {}).get("id")
    draft.title = (
        (snapshot.get("document") or snapshot.get("proposal") or {}).get("title")
        or snapshot["goal"]
    )[:120]
    draft.updated_at = int(time.time())
    db.flush()
    db.add(
        AuthoringRevision(
            task_id=draft.task_id,
            item_key=draft.item_key,
            revision=draft.revision,
            digest=draft.digest,
            snapshot=snapshot,
            request_key=body.request_key if body else write_key,
            request_hash=revision_request(body) if body else draft.digest,
            reason=reason,
            created_at=draft.updated_at,
        )
    )
    event(
        db,
        draft.task_id,
        draft.item_key,
        "revision",
        dict(revision=draft.revision, reason=reason, status=status),
    )


def create_draft(db, owner, task, body):
    owned_task(db, task, owner, lock=True)
    previous = same_request(db, task, body)
    if previous:
        return get_draft(db, task, previous.item_key)
    selection = (
        scope_for(db, owner, body.selection, body.kind) if body.selection else None
    )
    keys = set(
        db.scalars(
            select(AuthoringDraft.item_key).where(AuthoringDraft.task_id == task)
        )
    )
    keys.update(
        db.scalars(select(AuthoringItem.item_key).where(AuthoringItem.task_id == task))
    )
    check(len(keys) < 64, "本任务已达到 64 个题号，请另建任务")
    key = next(f"q{i}" for i in range(1, 66) if f"q{i}" not in keys)
    draft = AuthoringDraft(task_id=task, item_key=key, revision=0, session={})
    snapshot = fresh(body.goal, body.kind, selection)
    if body.from_item:
        from io import BytesIO
        from zipfile import ZipFile

        item = db.get(AuthoringItem, (task, body.from_item))
        check(
            item
            and item.status == "imported"
            and item.package
            and item.binding_status != "ready",
            "只能为本任务尚未绑定的题包补齐材料",
        )
        check(
            selection
            and item.repository == selection["repository"]
            and item.source_version == selection["version"]
            and item.kind == body.kind,
            "请使用原题的同一仓库、固定版本和题型",
        )
        with ZipFile(BytesIO(item.package)) as z:
            text = z.read("QUESTION.md").decode("utf-8-sig")
        check(
            len(text) <= 50000 and sources.visible_text(text),
            "请先检查本地题目文档的长度及敏感内容",
            422,
        )
        snapshot["original"] = dict(
            item_key=item.item_key, checksum=item.package_sha256, markdown=text
        )
    db.add(draft)
    save_revision(
        db,
        draft,
        snapshot,
        "new" if selection else "source_required",
        "create",
        body=body,
    )
    if body.choice:
        select_model(db, draft, snapshot, body.choice)
    return draft


def ensure_editable(db, draft, revision):
    check(draft.revision == revision, "题目已经更新，请刷新并对照较新的修订")
    check(draft.status != "published", "已发布版本不可更改，请新建修订任务")
    check(
        not active_run(db, draft.task_id), "本任务已有运行中的作业，请先暂停或等待完成"
    )


def edit(db, owner, task, key, body):
    owned_task(db, task, owner, lock=True)
    draft = get_draft(db, task, key)
    previous = same_request(db, task, body)
    if previous:
        check(previous.item_key == key, "请求编号已用于另一题")
        return draft
    ensure_editable(db, draft, body.revision)
    data = get_snapshot(db, draft)
    if body.choice:
        version = model_selection(db, draft, data)["version"]
        check(
            body.model_version == version
            or (body.model_version is None and not version),
            "模型设置已在其他页面更改，请刷新后再选择",
        )
    check(draft.status != "local" or body.transfer == "online", "该题已转到本地命题")
    check(
        db.get(AuthoringItem, (task, key)) is None,
        "该题号已经通过本地路径接收，不能重用",
    )
    status = "draft"
    reason = "edit"
    if body.transfer:
        status = (
            "local"
            if body.transfer == "local"
            else ("draft" if data["document"] else "new")
        )
        reason = body.transfer
    elif body.restore:
        check(body.restore < draft.revision, "请选择已有的更早修订")
        data = get_snapshot(db, draft, body.restore)
        status = (
            "draft" if data["document"] else ("waiting" if data["proposal"] else "new")
        )
        reason = "restore"
    elif body.document or body.variants is not None:
        check(data["decision"] and data["document"], "请先确认命题方案并取得草稿")
        data.pop("preparation", None)
        if body.document:
            check(body.document.kind == draft.kind, "更改题型需要重新确认命题方案")
            files = sources.selected(
                source_for(db, owner, draft.source_id), data["scope"]["files"]
            )
            for ref in body.document.sources.values():
                try:
                    ref.verify(files)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from None
            try:
                from app.authoring.prompts import align_index

                updated = align_index(apply_coding_rules(body.document)).model_dump(
                    mode="json"
                )
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
            check(
                all(
                    updated["fields"][k] == data["document"]["fields"][k]
                    for k in ("C1", "C2", "C4")
                ),
                "源码、命题目标与考试规则需要在调整范围中重新确认",
                422,
            )
            check(sources.safe_material(updated), "材料包含疑似凭据，请检查并移除", 422)
            data["document"] = updated
        if body.variants is not None:
            validate_variants(data, body.variants)
            if data["scope"]["reference"]:
                original = source_for(db, owner, data["scope"]["reference"]["id"])
                check(
                    body.variants["reference"]
                    == sources.selected(original, data["scope"]["writable"]),
                    "已固定修复版本，不可更改参考实现。如需更换，请调整命题范围。",
                    422,
                )
            data["variants"] = body.variants
        data["advice"] = None
    else:
        kind = body.kind or data["kind"]
        if body.selection:
            scope = scope_for(db, owner, body.selection, kind)
        else:
            check(kind == data["kind"], "更改题型请同时确认考生文件范围")
            scope = data["scope"]
        original = data.get("original")
        if original:
            check(
                scope
                and kind == data["kind"]
                and scope["repository"] == data["scope"]["repository"]
                and scope["version"] == data["scope"]["version"],
                "补齐材料必须保留原题的题型、仓库和版本",
            )
        before = data
        data = fresh(body.goal or before["goal"], kind, scope)
        prior = before.get("scope")
        if (
            prior
            and scope
            and prior["id"] == scope["id"]
            and set(prior["files"]) <= set(scope["files"])
            and prior["writable"] == scope["writable"]
            and prior["reference"] == scope["reference"]
            and kind == before["kind"]
            and data["goal"] == before["goal"]
        ):
            # Adding files is not a change of direction. Keep examiner intent
            # and the prior outline, never an approval or execution receipt.
            data["conversation"] = [
                row
                for row in before["conversation"]
                if row["role"] == "examiner" and not row.get("acknowledgement")
            ]
            if plan := before.get("proposal") or before.get("previous_plan"):
                data["previous_plan"] = {**plan, **(before.get("adjustment") or {})}
            if (before.get("decision") or {}).get("require_checks") or before.get(
                "requested_checks"
            ):
                data["requested_checks"] = True
        if original:
            data["original"] = original
        status = "new" if scope else "source_required"
        reason = "scope"
    draft.session = {}
    save_revision(db, draft, data, status, reason, body=body)
    if body.choice:
        select_model(db, draft, data, body.choice)
    return draft


def validate_variants(data, variants):
    if data["kind"] not in ("feature_extension", "bug_fix"):
        check(not variants, "文字题不接受代码补丁", 422)
        return
    allowed = set(data["scope"]["writable"])
    check(
        set(variants) == {"partial", "reference"}
        and all(
            v
            and set(v) <= allowed
            and all(
                len(s.encode()) <= 1048576 and sources.visible_text(s)
                for s in v.values()
            )
            for v in variants.values()
        ),
        "请为可编辑文件提供部分实现与参考实现",
        422,
    )


def proof_for(db, draft, role):
    return db.scalar(
        select(AuthoringProof)
        .join(
            AuthoringEvent,
            (AuthoringEvent.job_id == AuthoringProof.job_id)
            & (AuthoringEvent.kind == "queued")
            & (AuthoringEvent.task_id == AuthoringProof.task_id),
        )
        .where(
            AuthoringProof.task_id == draft.task_id,
            AuthoringProof.item_key == draft.item_key,
            AuthoringProof.revision == draft.revision,
            AuthoringProof.digest == draft.digest,
            AuthoringProof.role == role,
        )
        .order_by(AuthoringEvent.sequence.desc())
        .limit(1)
    )


def edit_feedback(evidence):
    review = dict(evidence["review"])
    behavior = evidence.get("behavior") or {}
    if traces := behavior.get("transitions"):
        review["transitions"] = traces
    observations = (evidence.get("verification") or {}).get("questions", {})
    measured = {
        key: q["observations"]
        for key, q in observations.items()
        if q.get("observations")
        and (not review.get("targets") or key in review["targets"])
    }
    if measured:
        review["measured"] = measured
        cases = {v["case"] for items in measured.values() for v in items.values()}
        if execution := behavior.get("execution"):
            review["execution"] = {k: v for k, v in execution.items() if k in cases}
    return review


def risk_source(db, draft, job):
    """Re-open the original dispute after an interrupted confirmation."""
    if (
        job
        and job.action == "release"
        and job.status in ("failed", "paused", "cancelled")
        and (job.revision, job.digest) == (draft.revision, draft.digest)
        and (decision := job.checkpoint.get("risk_decision"))
    ):
        source = db.get(AuthoringRun, decision["source"])
        return source if source and source.creator == job.creator else None
    return job


def trial_risk(draft, job, proof):
    """Read only sealed trial results for the exact reviewed revision."""
    if not (
        job
        and job.action == "release"
        and job.error_code == "TRIAL_CONTRAST"
        and job.status in ("failed", "paused")
        and (job.task_id, job.item_key, job.revision, job.digest)
        == (draft.task_id, draft.item_key, draft.revision, draft.digest)
        and draft.kind in ("repository_understanding", "code_review")
        and draft.status == "draft"
        and proof
        and proof.package
        and proof.evidence_hash == digest(proof.evidence)
        and proof.evidence_hash == job.checkpoint.get("proof_hash")
        and proof.evidence.get("draft") == draft.digest
        and proof.evidence["public"]["review"]["verdict"] == "通过"
    ):
        return None
    trials = job.checkpoint.get("trials")
    issue = job.checkpoint.get("contrast_failure") or {}
    if certificate.contrast_outcome(trials, issue) != "disputed":
        return None
    if not all(
        row.get("locked") is True
        and row.get("worker_completed") is True
        and all(
            row.get(k)
            for k in (
                "rule",
                "receipt",
                "submission_id",
                "suggestion_hash",
                "answers_hash",
            )
        )
        for row in trials
    ):
        return None
    contrast = {k: issue[k] for k in ("criterion", "maximum", "digest")}
    if issue.get("profile") == "standard":
        contrast["profile"] = "standard"
    # Compare actual locked grades, independent of the grader's commentary.
    baseline = trials[0]["scores"]
    changes = [
        dict(
            question=int(key[1]),
            sample=row["sample"],
            before=baseline[key],
            after=value,
            criterion=key,
        )
        for row in trials
        if row["sample"] in ("mistake", "equivalent")
        for key, value in sorted(row["scores"].items())
        if key != issue["criterion"]
        and key in baseline
        and value != baseline[key]
        and re.fullmatch(r"q[1-5]", key.split(".")[0])
    ]
    scores = {t["sample"]: t["scores"][issue["criterion"]] for t in trials}
    return dict(
        source=job.id,
        proof=proof.evidence_hash,
        hash=certificate.risk_hash(job.id, proof.evidence_hash, trials, contrast),
        other_changes=sorted({x["question"] for x in changes}),
        changes=changes,
        target_distinct=certificate.target_scores_differ(scores, issue["maximum"]),
        criterion=issue["criterion"],
        maximum=issue["maximum"],
        scores=scores,
        reason="\n".join(t["review_note"] for t in trials if t.get("review_note"))
        or trials[-1].get("contrast_reason"),
    )


def technical_feedback(job):
    checkpoint = job.checkpoint
    if (
        job.action == "release"
        and job.error_code == "TRIAL_CONTRAST"
        and checkpoint.get("contrast_failure")
    ):
        failure = checkpoint["contrast_failure"]
        return dict(
            stage="trial",
            issues=[checkpoint["feedback"]],
            conflicts={failure["probe"]["question"]: checkpoint["feedback"]},
            contrast=failure,
        )
    if job.step == "explanation" and (
        checkpoint.get("explanation_conflicts") or checkpoint.get("review_objections")
    ):
        disputed = checkpoint.get("review_objections") or {}
        conflicts = checkpoint.get("explanation_conflicts") or {}
        return dict(
            stage=job.step,
            issues=list(conflicts.values())
            + [s for rows in disputed.values() for s in rows],
            **({"targets": disputed} if disputed else {}),
            conflicts=conflicts,
            transitions=checkpoint.get("transitions", {}),
        )
    return dict(stage=job.step, issues=[checkpoint["feedback"]])


def pending_review(db, draft, data, last):
    """A blocked feasibility check can append a review-only revision.

    Recover the author's outstanding negative feedback, never a pass or a
    trial permission. Only the direct child of the exact rejected document
    may carry that work across this single review-only revision.
    """
    if (
        draft.status == "review"
        or (
            draft.status == "draft"
            and last
            and last.action == "release"
            and (risk := risk_source(db, draft, last))
            and risk.error_code == "TRIAL_CONTRAST"
        )
    ) and data.get("document"):
        from app.authoring import observed_claims

        return observed_claims.pending(data, proof_for(db, draft, "validation"))
    if not (
        last
        and draft.status == "blocked"
        and last.action == "draft"
        and last.status == "done"
        and last.revision + 1 == draft.revision
        and last.checkpoint.get("auto_repair")
        and last.checkpoint.get("parent")
        and data.get("document")
        and (data.get("advice") or {}).get("verdict") == "需核实"
        and (data.get("preliminary") or {}).get("verdict") == "需核实"
    ):
        return None
    current = db.get(AuthoringRevision, (draft.task_id, draft.item_key, draft.revision))
    if current.reason != "auto" or current.request_key != "result_" + last.id:
        return None
    proof = db.get(AuthoringProof, last.checkpoint["parent"])
    if not (
        proof
        and proof.role == "validation"
        and (proof.task_id, proof.item_key) == (draft.task_id, draft.item_key)
        and proof.revision == last.revision
        and proof.digest == last.digest
        and digest(proof.evidence) == proof.evidence_hash
        and proof.evidence["public"]["review"]["verdict"] == "需核实"
    ):
        return None
    previous = get_snapshot(db, draft, last.revision)
    expected = deepcopy(previous)
    expected.update(advice=data["advice"], preliminary=data["preliminary"])
    if (
        digest(previous) != last.digest
        or not data["conversation"]
        or data["conversation"][-1].get("role") != "reviewer"
    ):
        return None
    expected["conversation"].append(data["conversation"][-1])
    if digest(expected) != draft.digest or digest(data) != draft.digest:
        return None
    return edit_feedback(proof.evidence["public"])


def review_scope(data, proof):
    """Offer a new, limited authorization only for verified, out-of-scope findings."""
    previous = data.get("decision") or {}
    allowed = previous.get("review_scope") or [previous.get("question")]
    if not all(allowed) or data["kind"] not in (
        "repository_understanding",
        "code_review",
    ):
        return None
    if not proof or digest(proof.evidence) != proof.evidence_hash:
        return None
    review = proof.evidence["public"]["review"]
    targets = review.get("targets") or {}
    if (
        review["verdict"] != "需核实"
        or not targets
        or not set(targets)
        <= {f"q{i}" for i, _ in enumerate(data["document"]["questions"], 1)}
        or any(not reasons for reasons in targets.values())
    ):
        return None
    requested = sorted(int(k[1:]) for k in targets)
    return requested if set(requested) - set(allowed) else None


def can_repair(db, draft, data, last):
    if not data.get("document") or not last or last.revision != draft.revision:
        return False
    if last.action == "validate" and draft.status == "blocked":
        proof = proof_for(db, draft, "validation")
        return bool(proof and proof.evidence["public"]["review"]["verdict"] == "需核实")
    if last.status not in ("failed", "paused", "cancelled"):
        return False
    if last.action == "release" and last.error_code == "TRIAL_CONTRAST":
        target = (
            (last.checkpoint.get("contrast_failure") or {})
            .get("probe", {})
            .get("question")
        )
        scope = (data.get("decision") or {}).get("question")
        return bool(
            last.digest == draft.digest
            and draft.status == "draft"
            and target
            and (not scope or target == f"q{scope}")
            and last.checkpoint.get("feedback")
        )
    if last.action == "validate" and last.error_code in CORRECTABLE:
        return bool(last.checkpoint.get("feedback"))
    if (
        last.action == "draft"
        and last.checkpoint.get("auto_repair")
        and last.error_code not in ("BUDGET", "MODEL_CONFIGURATION")
    ):
        return True
    return any(v["revise"] for v in validation_issues(db, draft, data))


def enqueue(db, owner, task, key, body):
    owned_task(db, task, owner, lock=True)
    prior = db.scalar(
        select(AuthoringRun).where(
            AuthoringRun.task_id == task, AuthoringRun.request_key == body.request_key
        )
    )
    # Preserve request fingerprints from clients predating explicit repair consent.
    excluded = {
        name
        for name in (
            "auto_repair",
            "resume_id",
            "require_checks",
            "discussion_id",
            "review_scope",
            "trial_risk_hash",
            "trial_preview_hash",
            "trial_only",
        )
        if not getattr(body, name)
    }
    if body.model_version is None:
        excluded.add("model_version")
    fingerprint = digest(body.model_dump(mode="json", exclude=excluded))
    if prior:
        check(
            prior.item_key == key and prior.request_hash == fingerprint,
            "请求编号已用于另一操作",
        )
        return prior
    draft = get_draft(db, task, key)
    if body.action == "discuss" and draft.status == "published":
        check(
            draft.revision == body.revision and not active_run(db, task),
            "请刷新后再讨论",
        )
    else:
        ensure_editable(db, draft, body.revision)
    check(draft.status != "local", "请先切回在线命题")
    data = get_snapshot(db, draft)
    check(data["scope"] and data["scope"].get("consent_at"), "请先指定并授权可用的源码")
    check(data["skill"] == skill_digest(), "命题 Skill 已升级，请重新确认命题范围")
    check(sources.visible_text(body.message), "请移除对话中的凭据", 422)
    choice = model_selection(db, draft, data)
    check(
        body.model_version == choice["version"]
        or (body.model_version is None and not choice["version"]),
        "模型设置已更改，请刷新后确认",
    )
    if body.action != "release":
        check(choice["available"], "已选的模型或强度不再可用，请重新选择")
        check(
            choice["model"] != catalog.HELIUM or choice["allow_aihubmix"],
            "源码范围已变化，请重新授权 AIHubMix 和 Google 或改用 DeepSeek",
        )
    # Pre-selector clients have no model version. Keep their existing worker
    # routing until a choice is saved. They cannot bypass a saved selection.
    profile = (
        {k: choice[k] for k in ("model", "effort", "audit_model", "version")}
        if body.model_version is not None
        else None
    )
    revising = bool(data.get("document"))
    job_id = "job_" + uuid4().hex
    action = body.action
    if body.trial_only:
        check(
            action == "release"
            and not body.confirm
            and not body.trial_risk_hash
            and not body.resume_id,
            "仅试考不能同时确认入库",
            422,
        )
    risk_decision = None
    reuse_trial = False
    if body.trial_preview_hash:
        check(
            action == "release"
            and body.confirm
            and not body.resume_id
            and not body.trial_only
            and not body.trial_risk_hash,
            "请单独确认本版试考回执",
            422,
        )
    confirmed_at = int(time.time()) if body.confirm else None
    if body.trial_risk_hash:
        check(
            action == "release" and body.confirm and not body.resume_id,
            "请单独确认当前试考评分风险",
            422,
        )
    message = body.message
    replacement = None
    suggestion = None
    if body.review_scope:
        check(
            action == "draft"
            and body.auto_repair
            and body.confirm
            and body.proof_hash
            and draft.status == "blocked"
            and not any(
                (
                    message,
                    body.question,
                    body.require_checks,
                    body.discussion_id,
                    body.resume_id,
                )
            ),
            "请单独确认本版审核指出的小问范围",
            422,
        )
    if body.discussion_id:
        from app.authoring.dialogue import accepted

        check(
            action == "draft"
            and body.confirm
            and body.auto_repair
            and not body.resume_id,
            "请明确确认修改并自动复验",
            422,
        )
        message, replacement, receipt, suggestion = accepted(db, draft, owner, body)
        if replacement:
            data.update(proposal=replacement, plan_receipt=receipt, advice=None)
    if action == "discuss" or (action == "plan" and data.get("document")):
        check(
            data.get("document") and message, "请针对已有草稿提出问题或新方案方向", 422
        )
        check(
            not any(
                (
                    body.confirm,
                    body.auto_repair,
                    body.require_checks,
                    body.resume_id,
                    body.decision_id,
                    body.proof_hash,
                    body.question,
                )
            ),
            "讨论不能同时确认或改稿",
            422,
        )
        return _schedule(
            db,
            draft,
            owner,
            "discuss",
            job_id,
            body.request_key,
            fingerprint,
            dict(profile=profile, dialogue=dict(message=message, mode=action)),
        )
    check(not body.auto_repair or action == "draft", "请在确认方案或修订时授权", 422)
    if body.require_checks:
        check(
            (
                action == "draft"
                or (action == "plan" and message and data.get("proposal"))
            )
            and not body.resume_id
            and not body.question
            and data["kind"] == "repository_understanding"
            and any(preflight.editable(path) for path in data["scope"]["files"]),
            "逐问实测需要确认整道仓库理解题",
            422,
        )
    previous = db.scalar(recent_work(task, key).limit(1))
    if body.resume_id:
        check(
            previous
            and previous.id == body.resume_id
            and previous.revision == draft.revision
            and previous.digest == draft.digest
            and previous.action == action
            and resumable(previous)
            and not any(
                (
                    body.message,
                    body.confirm,
                    body.auto_repair,
                    body.question,
                    body.proof_hash,
                    body.decision_id,
                )
            ),
            "当前步骤已变化，请重新读取后继续",
        )
        # Continue under a new cancellation root. Never copy a live model
        # session, incomplete turn or approval to publish into a new job.
        checkpoint = {
            k: previous.checkpoint.get(k)
            for k in (
                "question",
                "questions",
                "limit_question",
                "cycle",
                "auto_repair",
                "feedback_for_revision",
                "example_feedback",
                "continue_review",
            )
        }
        previous_profile = previous.checkpoint.get("profile")
        checkpoint["profile"] = (
            previous_profile
            if previous_profile and previous_profile.get("version") == choice["version"]
            else profile
        )
        checkpoint["revising"] = previous.checkpoint.get("revising", revising)
        checkpoint["resumed_from"] = previous.id
        if action == "validate" and previous.checkpoint.get("image_binding"):
            # The creator, item, revision and digest have already been checked.
            # No measured outputs, trial state or approvals cross this boundary.
            checkpoint["resume_image"] = previous.checkpoint["image_binding"]
        if (
            previous.error_code in ("PROPOSAL_FORMAT", "PROBE_INCOMPLETE")
            and previous.action == "draft"
        ):
            reason = previous.checkpoint.get("feedback")
            if reason and sources.safe_material(reason):
                if previous.step.startswith(("probe", "examples")):
                    # The example designer runs before the writer and has a
                    # separate session. Send the diagnostic to its actual owner.
                    checkpoint["example_feedback"] = reason
                else:
                    # Keep the substance of an independent review on a technical
                    # retry. Formatting diagnostics must not replace its findings.
                    original = checkpoint.get("feedback_for_revision")
                    checkpoint["feedback_for_revision"] = (
                        {**original, "technical": reason}
                        if original
                        else dict(stage=previous.step, issues=[reason])
                    )
        return _schedule(
            db, draft, owner, action, job_id, body.request_key, fingerprint, checkpoint
        )
    feedback = None
    validation_record = None
    if action in ("plan", "draft"):
        carried = (
            pending_review(db, draft, data, previous)
            if action == "draft" and body.auto_repair and not message
            else None
        )
        if previous and (
            previous.revision != draft.revision or previous.digest != draft.digest
        ):
            previous = None
        if body.auto_repair:
            check(
                not data.get("document")
                or message
                or carried
                or can_repair(db, draft, data, previous),
                "请补充本次修订要求",
            )
            if (data.get("advice") or {}).get("verdict") == "需考官决定":
                check(bool(message), "请先回答待确认的问题")
            if (
                not carried
                and not message
                and previous
                and previous.error_code == "TRIAL_CONTRAST"
            ):
                number = int(
                    previous.checkpoint["contrast_failure"]["probe"]["question"][1:]
                )
                check(
                    body.question in (None, number), "请保留试考发现问题的小问范围", 422
                )
                body = body.model_copy(update={"question": number})
        if carried and carried.get("stage") == "explanation":
            feedback = carried
        elif (
            previous
            and previous.status == "failed"
            and not (
                previous.action in ("plan", "validate")
                and previous.error_code == "PROPOSAL_FORMAT"
            )
            and previous.checkpoint.get("feedback")
        ):
            feedback = technical_feedback(previous)
        elif draft.status == "blocked" and (
            proof := proof_for(db, draft, "validation")
        ):
            validation_record = proof
            feedback = edit_feedback(proof.evidence["public"])
        elif carried:
            feedback = carried
        if feedback and not sources.safe_material(feedback):
            feedback = None
    check(
        not body.message or action in ("plan", "draft"),
        "验证或发布不能同时修改要求",
        422,
    )
    check(not body.question or action == "draft", "请在修订草稿时选择小问", 422)
    if action == "plan" and message:
        data.pop("question_requirements", None)
        if body.require_checks:
            data["requested_checks"] = True
        else:
            data.pop("requested_checks", None)
        data["conversation"].append({"role": "examiner", "text": message})
        check(
            len(data["conversation"]) <= 80,
            "本题对话已达上限，请整理需求后重新确认范围",
        )
        if data.get("proposal"):
            data["previous_plan"] = {
                **data["proposal"],
                **(data.get("adjustment") or {}),
            }
        # A replacement proposal gets its own outline and receipt. Carry
        # earlier instructions as context, never as an overlay on the result.
        for name in ("adjustment", "adjustment_receipt", "amendment_outline"):
            data.pop(name, None)
        data.update(
            decision=None, proposal=None, document=None, variants={}, advice=None
        )
        save_revision(db, draft, data, "new", "message", write_key="_" + job_id)
    elif action == "draft":
        check(
            data["proposal"]
            and data["proposal"]["id"] == body.decision_id
            and body.confirm,
            "请核对当前方案并确认，不能代签或复用旧决定",
        )
        check(
            replacement or not brief.unbound(data),
            "旧方案尚未按题号保留你的要求，请刷新后选择「按指定题号重新整理」。",
        )
        check(data["kind"] in KIND_NAMES, "请先确认推荐题型")
        if message and data.get("document") and not replacement:
            # Keep the request fingerprint above unchanged for idempotency.
            # A whole-document default cannot erase an explicit narrow scope.
            target = constraints.scoped_target(message)
            if target:
                check(
                    body.question in (None, target) and not body.require_checks,
                    f"文字要求只修改第 {target} 问，请核对修订范围后再提交。",
                    422,
                )
                body = body.model_copy(update={"question": target})
        extension = review_scope(data, validation_record) if validation_record else None
        if body.review_scope or (
            extension and body.auto_repair and not message and not replacement
        ):
            check(
                extension
                and extension == body.review_scope
                and feedback
                and body.proof_hash == validation_record.evidence_hash,
                "审核涉及原范围以外的小问，请核对当前版本和允许修订的题号。",
            )
        retain_scope = bool(
            body.auto_repair
            and data.get("document")
            and not message
            and not replacement
            and not body.review_scope
            and not body.require_checks
            and (data.get("decision") or {}).get("question")
        )
        if retain_scope:
            old_question = data["decision"]["question"]
            check(
                body.question in (None, old_question),
                "沿用要求时不能改动其他小问，请先明确新的修订范围。",
                422,
            )
            body = body.model_copy(update={"question": old_question})
        if body.question:
            check(
                data["document"]
                and body.question <= len(data["document"]["questions"]),
                "小问已变化，请重新选择",
            )
        if data["kind"] in ("feature_extension", "bug_fix"):
            check(
                data["scope"]["writable"], "请先选择可编辑的 Python 文件并重新确认范围"
            )
        decision = dict(
            id=body.decision_id,
            approved_revision=draft.revision + 1,
            owner=owner,
            at=int(time.time()),
            text=message
            or (
                "沿用已确认的要求，根据验证反馈修订并复验。"
                if body.auto_repair and data.get("document")
                else (
                    "保留原考点，五问均在固定源码上实测。"
                    if body.require_checks
                    else "采用当前建议"
                )
            ),
        )
        check(
            len(data["conversation"]) < 80, "本题对话已达上限，请整理需求后重新确认范围"
        )
        if (
            body.require_checks
            or (data.get("decision") or {}).get("require_checks")
            or (
                not body.question
                and data["kind"] == "repository_understanding"
                and any(preflight.editable(p) for p in data["scope"]["files"])
                and constraints.all_checks_requested(message)
            )
        ):
            decision["require_checks"] = True
        if (
            decision.get("require_checks")
            and data["kind"] == "repository_understanding"
        ):
            decision["check_questions"] = list(range(1, 6))
        elif "check_questions" in data["proposal"]:
            decision["check_questions"] = list(data["proposal"]["check_questions"])
        if body.question:
            decision["question"] = body.question
            if data["kind"] in (
                "repository_understanding",
                "code_review",
            ) and (
                constraints.marks_only(message)
                or (retain_scope and data["decision"].get("marks_only"))
            ):
                decision["marks_only"] = True
        if body.discussion_id:
            decision["discussion_id"] = body.discussion_id
        if body.auto_repair and not message and feedback and data.get("document"):
            decision["review_changes"] = True
            limited = body.review_scope or (data.get("decision") or {}).get(
                "review_scope"
            )
            if limited and not replacement and not body.require_checks:
                check(
                    not body.question or body.question in limited,
                    "不在已确认的修订范围内",
                )
                decision["review_scope"] = limited
                decision["text"] = (
                    "按审核意见仅核对并修订第 "
                    + "、".join(map(str, limited))
                    + " 问，保留其他小问。"
                )
                if body.review_scope:
                    decision["review_proof"] = body.proof_hash
        if body.proof_hash and message and not body.review_scope:
            check(
                body.auto_repair
                and validation_record
                and feedback
                and validation_record.evidence_hash
                == body.proof_hash
                == digest(validation_record.evidence)
                and validation_record.evidence["public"]
                .get("verification", {})
                .get("profile")
                and feedback.get("verdict") == "需核实"
                and not replacement
                and not body.require_checks
                and not body.discussion_id,
                "请刷新后再补充本次审核的修订意见",
            )
            decision["retain_examples"] = True
            decision["review_changes"] = True
            feedback = {**feedback, "examiner_note": message}
        if suggestion:
            decision["suggestion"] = suggestion
        if replacement:
            data.pop("amendment_outline", None)
            decision["replanned"] = True
            data.pop("adjustment", None)
            data.pop("adjustment_receipt", None)
            feedback = None
            draft.session = {}
        elif (
            message
            and not decision.get("retain_examples")
            and data["proposal"].get("outline")
        ):
            data.pop("amendment_outline", None)
            decision["amend"] = True
            if not body.question:
                data["amendment_outline"] = list(
                    (data.get("adjustment") or data["proposal"])["outline"]
                )
        data["decision"] = decision
        if data["kind"] == "repository_understanding":
            # Bind new reader-facing audits to the approved revision. Do not
            # reinterpret existing receipts when a service is upgraded.
            data["review_assignment"] = True
            data["review_policy"] = "material-v1"
        elif data["kind"] == "code_review":
            data["review_policy"] = "source-review-2"
        data.pop("preliminary", None)
        # Resolve references such as "keep the same five topics" against
        # the proposal the examiner actually saw, before the author rewords it.
        basis = {}
        if (
            decision.get("amend")
            and not body.question
            and data.get("amendment_outline")
        ):
            basis = dict(
                proposal_id=decision["id"],
                previous_topics=data["amendment_outline"],
            )
        data["conversation"].append(
            {
                "role": "examiner",
                "text": decision["text"],
                "acknowledgement": not bool(message),
                **basis,
                **(
                    {"question": decision["question"]}
                    if decision.get("question")
                    else {}
                ),
            }
        )
        # Freeze the human wording at authorization time, not when a model
        # summarizes it. Older revisions and receipts remain byte-identical.
        data["question_requirements"] = brief.collect(data)
        save_revision(db, draft, data, "approved", "decision", write_key="_" + job_id)
    elif action == "validate":
        check(data["document"] and data["decision"], "请先完成并确认草稿")
        check(
            (data.get("preliminary") or {}).get("verdict")
            not in ("需核实", "需考官决定"),
            "修订范围尚未核实，请先完成修订再验证",
        )
        draft.status = "draft"
    elif action == "release":
        proof = proof_for(db, draft, "validation")
        from app.authoring import observed_claims

        check(
            not observed_claims.pending(data, proof),
            "材料与实测记录冲突，请先按原要求修订并重新验证。",
        )
        if body.trial_risk_hash:
            risk = trial_risk(draft, risk_source(db, draft, previous), proof)
            check(
                risk
                and risk["hash"] == body.trial_risk_hash
                and previous.creator == owner,
                "试考记录已变化，请刷新并重新核对评分风险",
            )
            risk_decision = dict(
                source=risk["source"],
                proof=risk["proof"],
                hash=risk["hash"],
                examiner=owner,
                at=confirmed_at,
            )
        check(
            (draft.status == "review" or risk_decision)
            and proof
            and (body.confirm or body.trial_only)
            and body.proof_hash == proof.evidence_hash,
            "请先核对并确认当前版本的验证结果",
        )
        check(releases_enabled(draft.kind), "此题型暂未开放试考发布，可先保留草稿", 403)
        if not risk_decision and not body.trial_only:
            preview = completed_trial(db, draft, proof)
            reuse_trial = bool(preview)
            warning = preview and certificate.score_warning(
                preview.checkpoint["trial_result"]["receipt"]
            )
            check(
                body.trial_preview_hash
                == (preview.checkpoint["preview_hash"] if warning else None),
                "请核对本版试考评分差异，确认后再入库",
            )
        if body.trial_only:
            check(
                proof.evidence["public"].get("verification", {}).get("profile")
                in ("standard", "expanded"),
                "当前版本须按原协议试考",
            )
            check(not completed_trial(db, draft, proof), "本版已有试考结果，请刷新")
        check(not db.get(AuthoringItem, (task, key)), "题号已入库，请重新载入")
    elif action == "plan":
        check(not data["document"] or body.message, "请说明需要修改的范围")
    return _schedule(
        db,
        draft,
        owner,
        action,
        job_id,
        body.request_key,
        fingerprint,
        dict(
            profile=profile,
            revising=revising,
            question=body.question,
            auto_repair=body.auto_repair,
            cycle=int(body.auto_repair),
            limit_question=body.question if body.auto_repair else None,
            feedback_for_revision=feedback,
            continue_review=bool(
                action == "draft"
                and body.auto_repair
                and (not message or (data.get("decision") or {}).get("retain_examples"))
                and feedback
                and (
                    feedback.get("verdict") == "需核实"
                    or feedback.get("stage") in ("explanation", "permissions", "trial")
                )
                and data.get("document")
            ),
            proof_hash=body.proof_hash,
            confirmed_at=confirmed_at,
            **({"trial_only": True} if body.trial_only else {}),
            **({"reuse_trial": True} if reuse_trial else {}),
            **(
                {"trial_preview_hash": body.trial_preview_hash}
                if body.trial_preview_hash
                else {}
            ),
            **({"risk_decision": risk_decision} if risk_decision else {}),
        ),
    )


def _schedule(db, draft, owner, action, job_id, request_key, fingerprint, checkpoint):
    task, key = draft.task_id, draft.item_key
    if checkpoint.get("auto_repair"):
        checkpoint["repair_limit"] = cycle_limit(get_snapshot(db, draft))
    now = int(time.time())
    delay = db.scalar(
        select(func.max(AuthoringRun.available_at)).where(
            AuthoringRun.creator == owner, AuthoringRun.error_code == "MODEL_LIMIT"
        )
    )
    job = AuthoringRun(
        id=job_id,
        task_id=task,
        item_key=key,
        creator=owner,
        revision=draft.revision,
        digest=draft.digest,
        action=action,
        request_key=request_key,
        request_hash=fingerprint,
        status="queued",
        step="queued",
        error_code=None,
        lease=None,
        deadline=0,
        available_at=max(now, delay or 0),
        attempts=0,
        calls=[],
        checkpoint=checkpoint,
        created_at=now,
        updated_at=now,
    )
    draft.updated_at = now
    db.add(job)
    db.flush()
    event(
        db, task, key, "queued", {"action": action, "revision": draft.revision}, job_id
    )
    return job


def resumable(job):
    # A reader who claimed to explain the observations but returned different
    # values did not complete its job. Allow a manual restart of verification
    # under the same decision, without rolling forward any approval. Genuine
    # doubts require examination and do not get this shortcut.
    findings = job.checkpoint.get("reconciliation") or {}
    inconsistent = (
        job.action == "validate"
        and job.error_code == "UNRESOLVED_CHECK"
        and bool(findings)
        and all(v.get("verdict") == "已解释" for v in findings.values())
    )
    return bool(
        # Resuming a manual validation preserves cycle=0 and auto_repair=False.
        # Only a previously authorised draft may resume writing.
        (
            job.action == "validate"
            or (job.action == "draft" and job.checkpoint.get("auto_repair"))
        )
        and (
            job.status in ("cancelled", "paused")
            or (
                job.status == "failed"
                and (
                    inconsistent
                    or job.error_code
                    in (
                        "MODEL_UNAVAILABLE",
                        "RUNTIME",
                        "NO_COMPLETION",
                        "PROPOSAL_FORMAT",
                        "PROBE_INCOMPLETE",
                        "CONTRAST",
                        "WORKER",
                    )
                )
            )
        )
    )


def cycle_limit(snapshot):
    from app.authoring import compact

    return 2 if compact.enabled(snapshot) else MAX_REPAIRS


def follow_up(db, draft, job, action, *, question=None, questions=None, feedback=None):
    """Called under the same task lock as the terminal event. Never impersonate an examiner."""
    assert job.status not in ACTIVE and action in ("draft", "validate")
    if not job.checkpoint.get("auto_repair"):
        return
    cycle = job.checkpoint.get("cycle", 0) + int(action == "draft")
    if not 1 <= cycle <= job.checkpoint.get("repair_limit", MAX_REPAIRS):
        return
    scope = job.checkpoint.get("limit_question")
    if action == "draft" and scope and (question != scope or questions):
        return
    if action == "draft" and not scope:
        limited = (get_snapshot(db, draft).get("decision") or {}).get("review_scope")
        if limited:
            targets = set((feedback or {}).get("targets") or {})
            if question:
                targets.add(f"q{question}")
            targets.update(f"q{n}" for n in questions or [])
            if not targets or targets - {f"q{n}" for n in limited}:
                return
    checkpoint = dict(
        profile=job.checkpoint.get("profile"),
        auto_repair=True,
        limit_question=scope,
        root=job.checkpoint.get("root", job.id),
        cycle=cycle,
        parent=job.id,
        question=question,
        questions=questions,
        feedback_for_revision=feedback,
    )
    child = _schedule(
        db,
        draft,
        job.creator,
        action,
        "job_" + uuid4().hex,
        "_auto_" + job.id,
        digest([action, draft.digest, checkpoint]),
        checkpoint,
    )
    event(
        db,
        draft.task_id,
        draft.item_key,
        "progress",
        dict(step="auto_" + action, cycle=cycle, question=question),
        child.id,
    )


def repair_validation(db, draft, job):
    if not job.checkpoint.get("auto_repair"):
        return
    if job.checkpoint.get("cycle", 0) >= job.checkpoint.get(
        "repair_limit", MAX_REPAIRS
    ):
        return
    # Contract repairs happen inside the originating turn. A malformed
    # response must never authorize another full content/review cycle.
    if job.action != "validate":
        return
    if job.error_code == "DISAGREEMENT":
        issues = validation_issues(db, draft, get_snapshot(db, draft))
        if not issues:
            return
        targets = sorted({v["question"] for v in issues if v["revise"]})
        if len(targets) == 1:
            follow_up(db, draft, job, "draft", question=targets[0])
        elif targets:
            follow_up(db, draft, job, "draft", questions=targets)
    elif job.error_code in CORRECTABLE:
        reason = job.checkpoint.get("feedback")
        if reason and sources.safe_material(reason):
            feedback = technical_feedback(job)
            targets = set(feedback.get("targets", {})) | set(
                feedback.get("conflicts", {})
            )
            question = None
            if len(targets) == 1 and feedback.get("stage") == "explanation":
                key = next(iter(targets))
                if key in {"q1", "q2", "q3", "q4", "q5"}:
                    question = int(key[1:])
            follow_up(db, draft, job, "draft", question=question, feedback=feedback)


def cancel(db, owner, task, key, jid):
    owned_task(db, task, owner, lock=True)
    job = db.get(AuthoringRun, jid)
    check(job and job.task_id == task and job.item_key == key, "没有这个作业", 404)
    if job.status not in ACTIVE and job.checkpoint.get("auto_repair"):
        # A click may race the atomic handoff. Never cancel a later examiner request.
        child = active_run(db, task)
        if (
            child
            and child.item_key == key
            and child.checkpoint.get("root") == job.checkpoint.get("root", jid)
        ):
            job = child
    if job.status in ACTIVE:
        job.status = "cancelled"
        job.lease = None
        job.deadline = 0
        job.updated_at = int(time.time())
        draft = get_draft(db, task, key)
        if job.action != "discuss":
            draft.session = {}
        event(db, task, key, "cancelled", job=job.id)
    return job


def usage(calls):
    return dict(
        requests=len(calls),
        uncertain=sum(
            not {"prompt_tokens", "completion_tokens"} <= c.get("actual", {}).keys()
            for c in calls
        ),
        input=sum(c.get("actual", {}).get("prompt_tokens", 0) for c in calls),
        output=sum(c.get("actual", {}).get("completion_tokens", 0) for c in calls),
        cached=sum(
            c.get("actual", {}).get("prompt_cache_hit_tokens", 0) for c in calls
        ),
    )


def model_usage(calls):
    by_model = {}
    for call in calls:
        name = MODELS.get(call.get("model"), "未记录型号") + effort_suffix(call)
        by_model.setdefault(name, []).append(call)
    return [dict(name=name, **usage(rows)) for name, rows in sorted(by_model.items())]


def job_info(row):
    return dict(
        id=row.id,
        item_key=row.item_key,
        revision=row.revision,
        action=row.action,
        can_resume=resumable(row),
        profile=row.checkpoint.get("profile"),
        source_issue=row.checkpoint.get("source_issue"),
        probe_preview=row.checkpoint.get("probe_preview", []),
        trial_only=bool(row.checkpoint.get("trial_only")),
        reuse_trial=bool(
            row.checkpoint.get("reuse_trial") or row.checkpoint.get("risk_decision")
        ),
        question=row.checkpoint.get("question"),
        limit_question=row.checkpoint.get("limit_question"),
        questions=row.checkpoint.get("questions"),
        repair_cycle=row.checkpoint.get("cycle", 0),
        repair_limit=row.checkpoint.get("repair_limit", MAX_REPAIRS),
        status=row.status,
        step=row.step,
        tested_questions=sorted(
            int(key[1:])
            for key in (row.checkpoint.get("partial_examples") or {}).get("rows", {})
            if re.fullmatch(r"q[1-5]", key)
        ),
        progress={
            k: v
            for k, v in row.checkpoint.get("progress", {}).items()
            if k in ("sample", "sample_index", "review_questions")
            and isinstance(v, str)
        },
        error_code=row.error_code,
        usage=usage(row.calls),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def list_item(row, run=None):
    status = row.status
    if run and run.status in ACTIVE:
        status = "verifying" if run.action in ("validate", "release") else "drafting"
    elif (
        run
        and run.revision == row.revision
        and run.status in ("failed", "cancelled", "paused")
    ):
        status = (
            "review"
            if run.error_code == "TRIAL_CONTRAST" and run.checkpoint.get("trials")
            else ("failed" if run.status == "failed" else "paused")
        )
    return dict(
        task_id=row.task_id,
        item_key=row.item_key,
        kind=row.kind,
        title=row.title,
        revision=row.revision,
        digest=row.digest,
        status=status,
        stage=row.status,
        updated_at=max(row.updated_at, run.updated_at if run else 0),
        online=row.status != "local",
    )


def recent_runs(task):
    return (
        select(AuthoringRun)
        .join(
            AuthoringEvent,
            (AuthoringEvent.job_id == AuthoringRun.id)
            & (AuthoringEvent.kind == "queued")
            & (AuthoringEvent.task_id == AuthoringRun.task_id),
        )
        .where(AuthoringRun.task_id == task)
        .order_by(AuthoringEvent.sequence.desc())
    )


def completed_trial(db, draft, proof):
    """A new seal, edit or different owner cannot inherit an earlier preview."""
    source = db.scalar(
        recent_runs(draft.task_id)
        .where(
            AuthoringRun.item_key == draft.item_key,
            AuthoringRun.action == "release",
            AuthoringRun.status == "done",
            AuthoringRun.revision == draft.revision,
            AuthoringRun.digest == draft.digest,
            (
                AuthoringRun.checkpoint["trial_only"].as_boolean().is_(True)
                | AuthoringRun.checkpoint["confirm_after_trial"].as_boolean().is_(True)
            ),
        )
        .limit(1)
    )
    if not source or source.checkpoint.get("proof_hash") != proof.evidence_hash:
        return None
    result = source.checkpoint.get("trial_result")
    if (
        not result
        or result.get("proof") != proof.evidence_hash
        or digest(result) != source.checkpoint.get("preview_hash")
    ):
        return None
    return source


def earlier_trial_warning(db, draft, proof):
    # A later complete pair must not hide an earlier grading interruption.
    # Keep the warning separate from the immutable preview and its scores.
    failure = db.scalar(
        recent_work(draft.task_id, draft.item_key)
        .where(
            AuthoringRun.action == "release",
            AuthoringRun.revision == draft.revision,
            AuthoringRun.digest == draft.digest,
            AuthoringRun.status == "failed",
            AuthoringRun.error_code == "TRIAL_FAILED",
            AuthoringRun.step == "grading",
            AuthoringRun.checkpoint["proof_hash"].astext == proof.evidence_hash,
        )
        .limit(1)
    )
    if failure:
        return "本版此前有一次评分未能通过核验。当前回执来自后续完成的试考，建议对照判分依据人工复核易错回答。"
    return None


def recent_work(task, key):
    return recent_runs(task).where(
        AuthoringRun.item_key == key, AuthoringRun.action != "discuss"
    )


def validation_issues(db, draft, snapshot):
    """A failed drafting attempt adds a decision but leaves the tested material intact."""
    if not snapshot.get("document") or draft.kind not in (
        "repository_understanding",
        "code_review",
    ):
        return []
    base = db.scalar(
        select(AuthoringRevision)
        .where(
            AuthoringRevision.task_id == draft.task_id,
            AuthoringRevision.item_key == draft.item_key,
            AuthoringRevision.revision <= draft.revision,
            AuthoringRevision.reason != "decision",
        )
        .order_by(AuthoringRevision.revision.desc())
        .limit(1)
    )
    if not base:
        return []
    run = db.scalar(
        recent_runs(draft.task_id)
        .where(
            AuthoringRun.item_key == draft.item_key,
            AuthoringRun.action == "validate",
            AuthoringRun.revision == base.revision,
            AuthoringRun.digest == base.digest,
        )
        .limit(1)
    )
    if not run or run.status != "failed" or run.error_code != "DISAGREEMENT":
        return []
    original = get_snapshot(db, draft, base.revision)
    if any(digest(original[k]) != digest(snapshot[k]) for k in ("document", "scope")):
        return []
    from app.authoring.verification import measured, revision_issues

    try:
        doc = Draft.model_validate(snapshot["document"])
        early = run.checkpoint.get("before_blind") is True
        if early:
            cases = [c for q in doc.questions for c in q.checks]
            wrong = {
                c.key: actual
                for c, actual, ok in measured(cases, run.checkpoint.get("observations"))
                if not ok
            }
            repeat = [c for c in cases if c.key in wrong]
            if not wrong or digest(wrong) != digest(
                {
                    c.key: actual
                    for c, actual, _ in measured(repeat, run.checkpoint.get("repeat"))
                }
            ):
                return []
        return revision_issues(
            doc,
            run.checkpoint.get("observations"),
            run.checkpoint.get("predictions"),
            before_blind=early,
        )
    except ValueError:
        # Incomplete legacy evidence is never a basis for suggesting a correction.
        return []


def assignment_evidence(evidence):
    """Expose only the signed comparison of the task and its actual wording."""
    result = {}
    sheets = (evidence["public"].get("verification") or {}).get("questions", {})
    for role, group in (evidence.get("checks") or {}).items():
        if not re.fullmatch(r"audit[2-5]?", role):
            continue
        for key, assessment in group["result"].items():
            if key not in sheets or not assessment.get("alignment"):
                continue
            item = dict(demand=assessment["demand"], alignment=assessment["alignment"])
            if sources.safe_material(item):
                result[key] = item
    return result


def current(db, draft):
    from app.authoring.dialogue import history
    from app.authoring.prompts import (
        legacy_check_request,
        requirements,
        verified_summary,
    )

    latest = db.scalar(recent_work(draft.task_id, draft.item_key).limit(1))
    snapshot = get_snapshot(db, draft)
    versions = db.execute(
        select(
            AuthoringRevision.revision,
            AuthoringRevision.digest,
            AuthoringRevision.reason,
            AuthoringRevision.created_at,
            AuthoringRevision.snapshot["document"]["title"]
            .astext.is_not(None)
            .label("has_document"),
            AuthoringRevision.snapshot["advice"]["verdict"]
            .astext.is_not(None)
            .label("has_advice"),
        )
        .where(
            AuthoringRevision.task_id == draft.task_id,
            AuthoringRevision.item_key == draft.item_key,
        )
        .order_by(AuthoringRevision.revision.desc())
    ).all()
    carried = pending_review(db, draft, snapshot, latest)
    result = {
        **list_item(draft, latest),
        "choice": model_selection(db, draft, snapshot),
        "automatic": True,
        "discussions": history(db, draft),
        "requirements": requirements(snapshot),
        "explored": ((snapshot.get("plan_receipt") or {}).get("exploration") or {}).get(
            "question"
        ),
        "needs_replan": brief.unbound(snapshot),
        "retain_original_topics": legacy_check_request(snapshot),
        "verified_summary": verified_summary(snapshot),
        "draft_count": sum(
            v.reason in ("draft", "auto", "edit")
            and v.has_document
            and (v.reason == "edit" or not v.has_advice)
            for v in versions
        ),
        "content": snapshot,
        "sequence": last_event(db, draft.task_id),
        "release_enabled": releases_enabled(draft.kind),
        "repair_limit": (
            cycle_limit(snapshot)
            if carried or can_repair(db, draft, snapshot, latest)
            else 0
        ),
        "job": job_info(latest) if latest else None,
        "feedback": (
            latest.checkpoint.get("feedback")
            if latest and latest.revision == draft.revision
            else None
        ),
        "history": [
            dict(
                revision=v.revision,
                digest=v.digest,
                reason=v.reason,
                created_at=v.created_at,
            )
            for v in versions
        ],
    }
    if carried:
        result["pending_review"] = dict(
            revision=latest.revision, issues=carried["issues"]
        )
        if carried.get("stage") == "explanation":
            result.update(stage="blocked", status="blocked", release_enabled=False)
            result["pending_review"]["measured_conflict"] = True
    source = risk_source(db, draft, latest)
    if not carried and source and source.error_code == "TRIAL_CONTRAST":
        risk = trial_risk(draft, source, proof_for(db, draft, "validation"))
        if risk:
            result["trial_risk"] = risk
            result["repair_limit"] = 0
            result["feedback"] = None
    if (
        draft.status in ("published", "review", "blocked") or result.get("trial_risk")
    ) and not (carried and carried.get("stage") == "explanation"):
        proof = proof_for(
            db, draft, "publication" if draft.status == "published" else "validation"
        )
        if proof:
            if draft.status == "blocked" and (limited := review_scope(snapshot, proof)):
                result["review_scope"] = limited
            result["proof"] = dict(
                hash=proof.evidence_hash, **proof.evidence.get("public", {})
            )
            if draft.status == "review":
                from app.authoring.incremental import needs_contrast_refresh

                if needs_contrast_refresh(proof.evidence):
                    result["proof"]["refresh_contrast"] = True
            if draft.status == "review" and (
                preview := completed_trial(db, draft, proof)
            ):
                receipt = preview.checkpoint["trial_result"]["receipt"]
                result["proof"].update(
                    trials=receipt["trials"],
                    trial_contrast=receipt["contrast"],
                    trial_preview=True,
                    trial_warning=earlier_trial_warning(db, draft, proof),
                )
                if warning := certificate.score_warning(receipt):
                    result["proof"].update(
                        trial_preview_hash=preview.checkpoint["preview_hash"],
                        trial_warning=" ".join(
                            filter(
                                None, [warning, result["proof"].get("trial_warning")]
                            )
                        ),
                    )
            if result.get("trial_risk"):
                result["proof"]["trials"] = source.checkpoint["trials"]
                result["proof"]["trial_contrast"] = {
                    k: result["trial_risk"][k] for k in ("maximum", "criterion")
                }
            # Preserve the original seal. Only expose the independent source
            # evidence, never relay/session metadata or a model transcript.
            observed = result["proof"].get("behavior", {}).get("mode") == "observations"
            if observed or snapshot.get("review_assignment"):
                inspected = (
                    proof
                    if proof.role == "validation"
                    else proof_for(db, draft, "validation")
                )
                if (
                    inspected
                    and inspected.evidence_hash
                    == proof.evidence.get("validation_hash", proof.evidence_hash)
                    and digest(inspected.evidence) == inspected.evidence_hash
                ):
                    if observed:
                        result["proof"]["citations"] = (
                            inspected.evidence.get("behavior", {})
                            .get("blind", {})
                            .get("citations", {})
                        )
                    if snapshot.get("review_assignment"):
                        result["proof"]["assignments"] = assignment_evidence(
                            inspected.evidence
                        )
    if snapshot["document"]:
        from app.authoring.compiler import public

        document = Draft.model_validate(snapshot["document"])
        result["preview"] = public(document)
        if latest and latest.status == "failed" and latest.revision == draft.revision:
            if (
                latest.action == "validate"
                and latest.digest == draft.digest
                and latest.error_code == "UNRESOLVED_CHECK"
                and "proof" not in result
            ):
                from app.authoring.verification import disputed_observations

                result["disputed_checks"] = disputed_observations(
                    document, latest.checkpoint
                )
            if latest.step == "explanation" and latest.digest == draft.digest:
                reasons = dict(latest.checkpoint.get("explanation_conflicts", {}))
                for key, issues in latest.checkpoint.get(
                    "review_objections", {}
                ).items():
                    reasons[key] = "\n".join(
                        filter(
                            None,
                            [
                                reasons.get(key),
                                "独立审核提出疑问：" + "；".join(issues),
                            ],
                        )
                    )
                result["explanation_issues"] = [
                    {"question": int(key[1]), "message": message}
                    for key, message in sorted(reasons.items())
                    if re.fullmatch(r"q[1-5]", key)
                ]
            issues = validation_issues(db, draft, snapshot)
            if issues:
                result["validation_issues"] = [
                    {key: issue[key] for key in ("question", "revise", "message")}
                    for issue in issues
                ]
                if latest.error_code == "DISAGREEMENT":
                    result["feedback"] = "\n".join(v["message"] for v in issues)[:1600]
    return result


def expense_report(db, task):
    # Select counters and trial metadata only. Do not hydrate the large
    # checkpoints (drafts, raw proposals, programs) for a meter refresh.
    rows = db.execute(
        select(
            AuthoringRun.id,
            AuthoringRun.item_key,
            AuthoringRun.revision,
            AuthoringRun.action,
            AuthoringRun.status,
            AuthoringRun.attempts,
            AuthoringRun.calls,
            AuthoringRun.checkpoint["trials"].label("trials"),
            # Old calls have a role but no phase. Only project the revision
            # indicators, never the feedback text or the rest of the draft.
            func.jsonb_build_object(
                "cycle",
                AuthoringRun.checkpoint["cycle"],
                "revising",
                or_(
                    *(
                        AuthoringRun.checkpoint[key].astext.not_in(
                            ["", "0", "false", "[]", "{}"]
                        )
                        for key in metering.REVISION_MARKERS
                    )
                ),
            ).label("checkpoint"),
        )
        .where(AuthoringRun.task_id == task)
        .order_by(AuthoringRun.created_at, AuthoringRun.id)
    )
    return metering.statement(rows)


def job_task(db, owner, task):
    owned_task(db, task, owner)
    drafts = db.scalars(
        select(AuthoringDraft)
        .where(AuthoringDraft.task_id == task)
        .order_by(AuthoringDraft.item_key)
    ).all()
    jobs = db.scalars(recent_runs(task)).all()
    recent = {}
    for job in jobs:
        if job.action == "discuss":
            continue
        if job.item_key not in recent or job.status in ACTIVE:
            recent[job.item_key] = job
    calls = [call for j in jobs for call in j.calls if not call.get("submission")]
    return dict(
        id=task,
        read_only=not enabled(),
        items=[
            list_item(d, recent.get(d.item_key))
            for d in sorted(drafts, key=lambda row: int(row.item_key[1:]))
        ],
        active=next((job_info(j) for j in jobs if j.status in ACTIVE), None),
        usage=usage(calls),
        model_usage=model_usage(calls),
        fees=expense_report(db, task),
        models=pricing.menu(),
    )
