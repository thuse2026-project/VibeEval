"""Read-only examiner conversations, tied to one immutable revision.

A suggestion never enters the approved brief on its own. Only a separate,
explicit draft request can promote a sealed suggestion or replacement plan.
"""

from copy import deepcopy

from pydantic import Field, model_validator

from app.authoring import prompts, records, sources
from app.authoring.constraints import discussion_target, rubric_target
from app.authoring.constraints import scoped_target as explicit_target
from app.authoring.draft import Detail, Key, Strict
from app.db.models import AuthoringRun
from app.exam_flow.types import digest


class Reply(Strict):
    answer: str = Field(min_length=1, max_length=4000)
    refs: list[Key] = Field(min_length=1, max_length=12)
    change: Detail | None = None
    question: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def target(self):
        if self.question and not self.change:
            raise ValueError("仅在提出可执行修订建议时填写 question")
        return self


def validate(result, doc, message=""):
    reply = Reply.model_validate(result)
    if not set(reply.refs) <= doc["sources"].keys():
        raise ValueError("refs 只能使用 document.sources 中的编号")
    if reply.question and reply.question > len(doc["questions"]):
        raise ValueError("修订建议超出已有题号")
    target = explicit_target(message)
    if target and reply.change and reply.question != target:
        raise ValueError(
            f"考官限定只改第 {target} 问，请同步核对 change 和 question，不能扩大范围"
        )
    return reply.model_dump(mode="json")


def history(db, draft, *, current_only=False):
    # Fetch neither raw model transcripts nor session identifiers.
    job = AuthoringRun
    recent = records.recent_runs(draft.task_id).where(
        job.item_key == draft.item_key, job.action == "discuss"
    )
    if current_only:
        recent = recent.where(
            job.revision == draft.revision,
            job.digest == draft.digest,
            job.status == "done",
        ).limit(4)
    rows = db.execute(
        recent.with_only_columns(
            job.id,
            job.revision,
            job.digest,
            job.status,
            job.error_code,
            job.created_at,
            job.checkpoint["dialogue"],
        )
    ).all()
    return [
        dict(
            id=jid,
            revision=rev,
            current=(rev == draft.revision and seal == draft.digest),
            status=status,
            error_code=error,
            created_at=at,
            **turn,
        )
        for jid, rev, seal, status, error, at, turn in reversed(rows)
        if turn
    ]


def discussion_evidence(public):
    """Project current facts for advice without replaying invalidated outputs.

    The complete prediction history stays in the examiner's evidence panel.
    An intentionally wrong trial variant must never become an example answer
    in a subsequent edit. Do not forward grading receipts or candidate IDs.
    """
    behavior = dict(public.get("behavior") or {})
    review = dict(public.get("review") or {})
    review.pop("contrast", None)
    behavior.pop("initial_expectations", None)
    behavior.pop("predictions", None)
    evidence = dict(behavior=behavior, review=review)
    if behavior.get("reconciliation"):
        evidence["rechecked_cases"] = list(behavior["reconciliation"])
    verification = public.get("verification") or {}
    if verification.get("profile"):
        evidence["question_checks"] = {
            key: dict(verdict=q["verdict"], issues=q.get("issues", []))
            for key, q in verification["questions"].items()
        }
    elif verification:
        evidence["question_checks"] = {
            key: {
                "verdict": q["verdict"],
                "basis": q["basis"],
                "marks": {m: link["basis"] for m, link in q["marks"].items()},
                **({"resolution": q["resolution"]} if q.get("resolution") else {}),
            }
            for key, q in verification["questions"].items()
        }
    if public.get("trials") and public.get("published_at"):
        point = (public.get("trial_contrast") or {}).get("criterion")
        evidence["isolated_trials"] = [
            dict(
                sample=t["sample"],
                total=t["total"],
                criterion=point,
                points=(t.get("scores") or {}).get(point),
            )
            for t in public["trials"]
        ]
    return evidence


def context(db, draft):
    recent = history(db, draft, current_only=True)
    # The same revision can be checked again. A previously approved report
    # does not describe the current state if that new attempt has failed.
    proof = (
        records.proof_for(
            db, draft, "publication" if draft.status == "published" else "validation"
        )
        if draft.status in ("review", "blocked", "published")
        else None
    )
    latest = db.scalar(records.recent_work(draft.task_id, draft.item_key).limit(1))
    interruption = None
    if (
        latest
        and latest.revision == draft.revision
        and latest.digest == draft.digest
        and latest.status in ("failed", "paused", "cancelled")
    ):
        interruption = dict(
            action=latest.action,
            step=latest.step,
            status=latest.status,
            code=latest.error_code,
        )
        note = latest.checkpoint.get("feedback")
        if isinstance(note, str) and sources.visible_text(note):
            interruption["feedback"] = note[:1600]
    evidence = None
    if proof and digest(proof.evidence) == proof.evidence_hash:
        evidence = discussion_evidence(proof.evidence["public"])
    return dict(
        recent=[
            dict(
                ask=r["message"],
                answer=r.get("reply", {}).get("answer")
                or r.get("proposal", {}).get("summary"),
            )
            for r in recent
        ],
        evidence=evidence,
        interruption=interruption,
    )


def focus(packet):
    """Keep the public wording and all confirmed decisions for a scoped edit.

    Do not repeatedly send unrelated test runs, solutions and rubrics. Case
    identifiers are opaque, so derive ownership from the immutable document.
    """
    target = discussion_target(packet["message"]) or rubric_target(packet["message"])
    doc = packet["document"]
    if (
        not target
        or doc["kind"] != "repository_understanding"
        or target > len(doc["questions"])
    ):
        return packet
    questions = [
        (
            item
            if i == target
            else {
                "title": item["title"],
                "body": item["body"],
                "total_points": sum(mark["points"] for mark in item["marks"]),
            }
        )
        for i, item in enumerate(doc["questions"], 1)
    ]
    result = {
        **packet,
        "document": {**doc, "questions": questions},
        "focus": f"仅第 {target} 问提供全部私有材料与可用核验记录。其余各问只显示题面和总分供对照，未展示不表示没有验证。保留原编号。",
    }
    if not packet.get("evidence"):
        return result
    keys = {c["key"] for c in questions[target - 1].get("checks", [])}
    item_key = f"q{target}"
    evidence = deepcopy(packet["evidence"])
    behavior = evidence.get("behavior") or {}
    for name in ("results", "repeat"):
        run = behavior.get(name)
        if run and "checks" in run:
            run["checks"] = [c for c in run["checks"] if c["key"] in keys]
    for name in ("execution", "transitions", "reconciliation"):
        if behavior.get(name):
            behavior[name] = {k: v for k, v in behavior[name].items() if k in keys}
    if "question_checks" in evidence:
        by_q = evidence["question_checks"]
        evidence["question_checks"] = {k: v for k, v in by_q.items() if k == item_key}
    if "rechecked_cases" in evidence:
        evidence["rechecked_cases"] = [
            k for k in evidence["rechecked_cases"] if k in keys
        ]
    return {**result, "evidence": evidence}


def advisor_packet(packet):
    """Bind each visible question to its number and, if available, the old brief.

    The old brief describes the context of a change, not proof that the
    examiner asked for every change in the manuscript. Never infer a mapping
    when the number of topics differs from the number of questions.
    """
    packet = focus(packet)
    doc = packet["document"]
    topics = packet.get("original_outline")
    paired = (
        doc["kind"] == "repository_understanding"
        and isinstance(topics, list)
        and len(topics) == len(doc["questions"])
    )
    rows = []
    for n, item in enumerate(doc["questions"], 1):
        row = dict(number=n)
        if paired:
            row["prior_topic"] = topics[n - 1]
        rows.append({**row, **item})
    return {**packet, "document": {**doc, "questions": rows}}


def discuss(agent):
    data = deepcopy(agent.inputs.data)
    checkpoint = agent.inputs.checkpoint
    turn = deepcopy(checkpoint["dialogue"])
    doc = data["document"]
    conversation = checkpoint["conversation_context"]
    if turn["mode"] == "plan":
        data["conversation"].append(dict(role="examiner", text=turn["message"]))
        result, receipt = agent.ask(
            "replan",
            "discuss",
            prompts.plan_prompt(
                data,
                dict(
                    previous_titles=[q["title"] for q in doc["questions"]],
                    discussion_only=conversation["recent"],
                ),
            ),
            lambda row: prompts.plan(data, agent.inputs.files, row, online=True),
            lambda row: {v["path"] for v in row["sources"].values()},
        )
        turn["proposal"] = result
    else:
        packet = dict(
            **prompts.manuscript_context(data),
            document=prompts.with_source_ranges(doc),
            **conversation,
            message=turn["message"],
        )
        request = (
            prompts.header("命题顾问，仅讨论当前版本")
            + """
先回答最新 message。结合具体题干、试考回答、评分细则和所选真实源码，直接给出简明解释和判断。
提到具体题号时先按 number 回答该问。与原方案比较时对照 prior_topic（来自 original_outline）、考官原话与当前题干，直说本问保留或偏离了什么。其他小问无法替本问完成考点。考官只补充场景或输入时，不能把作者另行改变考点说成考官要求或技术必然。未经记录的设计动机只能作为推测。
询问题面提示时把每问标题、设问与计分条件逐项对照。部分泄露也要指出，例如题干给出了某种结果类型，即使仍须推导具体值、对应位置或原因，也要分别说明已给和待推导的部分。
除非要求详细展开，优先在 300 字以内答清楚，避免大段重复原题。refs 选择真正支撑结论的实现行，不能只列入口或无关函数。
recent 是尚未采纳的讨论，不能替代已确认需求。evidence 仅含当前已有的核验记录，空时不能声称验证过。
interruption 是本版最近一次未完成的操作。问到进度时用考官易懂的话说明当前停在哪里、哪些已保留、能否按原要求继续。只解释反馈，不自行执行或声称已修好。
明确区分草稿预期、独立预测、固定源码运行结果和审核意见。证据不足要指出。
document 中 expected 是本版草稿预期。behavior.results.checks[].actual 为固定源码实测。rechecked_cases 是初次盲推与实测有分歧、重新核验过的用例，原预测在工作台的验证与审核中查看，不猜测旧值。
question_checks 是逐问审核者的判断和评分依据。isolated_trials 仅指入库时的隔离试考，不能当成实际考生成绩。没有相应证据时不要宣称试考或入库已通过。
询问如何给分时，逐项依据本版同一小问 marks 的 anchor 和 points，区分结论、不同理由、未交代的信息。只解释每项实际要求，不用源码或参考答案增设门槛。
用“第几项、考查什么、几分”指代评分点，不要向考官展示内部评分键、核验编号和数据字段名。源码里的函数名、参数和字面量保持原文。
对假设中的单个错误，指出哪条原文直接涉及它，明确不受影响的独立评分点。不要跨项重复扣分。未给完整作答时说明尚不能判断的部分，不推断遗漏，不报确定总分。不要把讨论意见说成已判分或已修改。
普通咨询、质疑和假设讨论只解释，change 和 question 均为 null。明确希望修订时，在 change 中提供一条
可单独确认执行的具体改稿要求（保留用户的限定，含需同步修改的评分与核验），仅改一问必须用 question 指定题号，
整题调整用 null。原话中明确的数量、值、分配和排除项必须严格保留，不得扩大成备选范围。建议只说明必要变更。
更换命题方向建议先讨论新方案。你无权更改、发布或承诺操作已完成，不替考官确认。
返回 {"answer":"给考官的自然语言回复","refs":["document.sources 的编号"],"change":null,"question":null}。
"""
            + prompts.json_text(advisor_packet(packet))
        )
        result, receipt = agent.ask(
            "discuss",
            "discuss",
            request,
            lambda row: validate(row, doc, turn["message"]),
            lambda row: {doc["sources"][ref]["path"] for ref in row["refs"]},
        )
        turn["reply"] = result
        # Keep a copy from this exact revision, outside the model's response.
        # Later edits must not change the authority behind an old explanation.
        target = rubric_target(turn["message"])
        if target and target <= len(doc["questions"]):
            marks = doc["questions"][target - 1]["marks"]
            if marks:
                turn["rubric"] = dict(
                    question=target,
                    marks=[dict(points=m["points"], anchor=m["anchor"]) for m in marks],
                )
    lease = agent.lease
    with lease.transaction() as (db, job, _):
        job.checkpoint = {**job.checkpoint, "dialogue": turn, "reply_receipt": receipt}
        lease.complete(db, job)


def accepted(db, draft, owner, body):
    """Require a fresh, exact suggestion and an explicit matching scope."""
    job = db.scalar(
        records.recent_runs(draft.task_id)
        .where(
            AuthoringRun.item_key == draft.item_key,
            AuthoringRun.action == "discuss",
            AuthoringRun.status == "done",
        )
        .limit(1)
    )
    records.check(
        job
        and job.creator == owner
        and job.id == body.discussion_id
        and job.revision == draft.revision
        and job.digest == draft.digest,
        "讨论对应的版本或建议已变化，请核对最新材料",
    )
    turn = job.checkpoint["dialogue"]
    receipt = job.checkpoint["reply_receipt"]
    result = turn.get("proposal") or turn.get("reply")
    records.check(
        result
        and receipt.get("output_hash") == digest(result)
        and sources.safe_material(result),
        "讨论记录不完整，请重新讨论",
    )
    target = result.get("question") if "reply" in turn else None
    records.check(
        not body.message and body.question == target,
        "修改范围与待确认建议不一致，请重新核对",
    )
    if "reply" in turn:
        records.check(result.get("change"), "普通咨询没有待执行的修改")
        limit = explicit_target(turn["message"])
        records.check(
            not limit or target == limit,
            "建议与原话的范围不符，请重新讨论或直接指定修订范围",
        )
        return turn["message"], None, None, result["change"]
    records.check(result["id"] == body.decision_id, "请明确确认新的方案")
    return turn["message"], result, receipt, None
