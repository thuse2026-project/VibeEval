"""Worker-side proof construction and re-verification before a paid trial."""

from app.authoring import (
    catalog,
    compact,
    constraints,
    facts,
    incremental,
    prompts,
    sources,
)
from app.authoring.agent import audit_role, effort_of, require_tools
from app.authoring.jobs import Rejected
from app.authoring.opencode import EFFORTS, MODEL, MODELS, RunError, effort_suffix
from app.exam_flow.types import digest


def context_hash(source, skill):
    return digest([facts.PROTOCOL, source, skill])


def checked_read(entry, context, model, prompt, validate, paths, *, effort=None):
    receipt = entry["receipt"]
    result = validate(entry["result"])
    require_tools(receipt["tools"], paths(result))
    if (
        model not in MODELS
        or receipt["model"] != model
        or not catalog.supported(model, receipt.get("effort", "none"), legacy=True)
        or (effort is not None and receipt.get("effort", "none") != effort)
        or not receipt["session_hash"]
        or entry["context"] != context
        or receipt["input_hash"] != digest(prompt)
        or digest(result) != receipt["output_hash"]
        or digest(entry["result"]) != digest(result)
    ):
        raise ValueError("核验材料或模型回执已变更")
    return result


def read(agent, key, prompt, validate, paths):
    context = context_hash(agent.source, agent.inputs.data["skill"])
    model = agent.model_for(key)
    prior = agent.inputs.checkpoint.get("prior_evidence") or {}
    if key in prior and key not in agent.journal:
        item = prior[key]
        try:
            result = checked_read(
                item, context, model, prompt, validate, paths, effort=effort_of(agent)
            )
            if audit_role(key) and any(
                item.get("issues") for name, item in result.items() if name != "probe"
            ):
                raise ValueError("上一轮曾退回本组，须重新审核")
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            pass
        else:
            agent.lease.step("reuse_" + key, model=model)
            saved = {**item, "reused_from": prior["job"]}
            agent.lease.save(**{key + "_read": saved})
            return saved
    result, receipt = agent.ask(key, key, prompt, validate, paths)
    entry = dict(context=context, result=result, receipt=receipt)
    checked_read(
        entry, context, model, prompt, validate, paths, effort=effort_of(agent)
    )
    agent.lease.save(**{key + "_read": entry})
    return entry


def reads(proof):
    return ["solve", *sorted(k for k in proof if audit_role(k))]


def separate(data, behavior, proof, final, *, interrupted=None):
    sessions = [
        data["author_receipt"]["session_hash"],
        data["preliminary"]["receipt"]["session_hash"],
        *(
            r["session_hash"]
            for r in [(data.get("preparation") or {}).get("receipt")]
            if r
        ),
        *(
            behavior[k]["session_hash"]
            for k in ("blind", "reconciliation_receipt")
            if k in behavior
        ),
        *(proof[k]["receipt"]["session_hash"] for k in reads(proof)),
        *([final["session_hash"]] if final else []),
        *(
            [digest([interrupted["scope"], interrupted["session"]])]
            if interrupted
            else []
        ),
    ]
    if (
        not all(sessions)
        or len(set(sessions)) != len(sessions)
        or data["plan_receipt"]["session_hash"] in sessions[1:]
    ):
        raise RunError("REVIEW_REQUIRED")


def review_groups(grid, proof):
    """Reconstruct the partition from the recorded profile, never live config."""
    effort = proof["audit"]["receipt"].get("effort", "none")
    if effort not in EFFORTS:
        raise ValueError("审核思考设置无效")
    groups = facts.batches(grid, effort=effort)
    expected = {"solve", "grid_hash", *groups}
    if proof.get("pending_audit"):
        expected.add("pending_audit")
    if set(proof) != expected:
        raise ValueError("逐问审核记录不完整")
    receipts = (proof[key]["receipt"] for key in groups)
    profiles = {(r["model"], r.get("effort", "none")) for r in receipts}
    if len(profiles) != 1:
        raise ValueError("审核模型或思考设置已变更")
    return groups


def assessments(grid, proof):
    groups = review_groups(grid, proof)
    combined = {}
    for key in groups:
        result = proof[key]["result"]
        if combined.keys() & result.keys():
            raise ValueError("重复的逐问审核记录")
        combined.update(result)
    return combined


def presentation(doc, grid, proof):
    audit = assessments(grid, proof)
    contrast = audit.get("probe")
    return dict(
        protocol=facts.PROTOCOL,
        contrast=(
            dict(
                **contrast,
                anchor=grid["questions"][contrast["question"]]["marks"][
                    contrast["mark"]
                ]["anchor"],
            )
            if contrast
            else None
        ),
        models={
            k: proof[k]["receipt"]["model"] + effort_suffix(proof[k]["receipt"])
            for k in ("solve", "audit")
        },
        reused=[k for k in reads(proof) if proof[k].get("reused_from")],
        questions=facts.summarize(doc, grid, proof["solve"]["result"], audit),
    )


def review_grid(data, doc, behavior, answers):
    grid = facts.facts(
        doc, behavior, answers, data["author_receipt"].get("review_responses")
    )
    grid["examiner"] = constraints.directions(data)
    if data.get("review_policy") == "material-v1":
        grid["policy"] = data["review_policy"]
    if data.get("review_assignment") and doc.kind == "repository_understanding":
        for sheet in grid["questions"].values():
            sheet["check_assignment"] = True
    for name, amendment in constraints.amendment_basis(data).items():
        if name in grid["questions"]:
            grid["questions"][name]["amendment"] = amendment
    return grid


def _interrupted_session(agent, prior):
    group = prior["group"]
    attempts = prior["attempts"]
    first = attempts[0]
    if (
        not audit_role(group)
        or not first["session"]
        or not first["scope"]
        or any(
            t["model"] != agent.model_for(group)
            or t.get("effort", "none") != effort_of(agent)
            or t["role"] != group
            or t["session"] != first["session"]
            or t["scope"] != first["scope"]
            for t in attempts
        )
    ):
        raise ValueError("中断记录不属于同一审核会话")
    return group, attempts


def interrupted_objections(agent, doc, prior):
    """Salvage complete negative feedback, without issuing a positive receipt.

    An explicit resume is already tied to one unchanged draft by agent.inputs.
    Only use a full set of review rows from the same reviewer with all required
    reads. Any uncertainty means the regular independent review runs again.
    """
    if not prior or doc.coding:
        return {}
    try:
        group, attempts = _interrupted_session(agent, prior)
        grid = review_grid(
            agent.inputs.data,
            doc,
            dict(mode="observations", results=prior["observations"]),
            prior["solve"],
        )
        packet = facts.batches(grid, effort=effort_of(agent))[group]
        tools = [tool for turn in attempts for tool in turn["tools"]]
        require_tools(tools, facts.audit_files(packet))
        row = prompts.parse(attempts[-1]["result"], reviewing=True)
        audit = facts.assessments(doc, packet, row)
        return facts.objections(packet, audit)
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return {}


def partial_objections(agent, doc, key, packet):
    """A broken sibling may not erase a valid objection or authorize a pass."""
    if doc.coding or packet.get("policy") != "material-v1":
        return {}
    try:
        attempts = [agent.journal[key]]
        if key + "_repair" in agent.journal:
            attempts.append(agent.journal[key + "_repair"])
        _interrupted_session(agent, dict(group=key, attempts=attempts))
        if attempts[0]["request"] != digest(facts.audit_prompt(packet)):
            return {}
        require_tools(
            [t for a in attempts for t in a["tools"]], facts.audit_files(packet)
        )
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return {}
    blocked = {}
    for turn in attempts:
        try:
            row = prompts.parse(turn["result"], reviewing=True)
        except (KeyError, IndexError, ValueError, AttributeError, TypeError):
            continue
        for name, sheet in packet["questions"].items():
            if not isinstance(row, dict) or not facts.negative(row.get(name)):
                continue
            try:
                checked = facts.check_question(sheet, row[name], doc.coding)
                objections = facts.objections(
                    dict(packet, questions={name: sheet}), {name: checked}
                )
                if sources.safe_material(objections):
                    for label, reasons in objections.items():
                        blocked[label] = list(
                            dict.fromkeys(blocked.get(label, []) + reasons)
                        )
            except (KeyError, IndexError, ValueError, AttributeError, TypeError):
                continue
    return blocked


def pending_questions(agent, doc, grid, prior):
    """Carry only questions, never an evaluation, from an unsealed reply.

    A new run has already obtained independent answers and execution evidence.
    Require the identical reviewer input, including those observations and the
    full authorized context, before showing any prior doubts to a fresh reader.
    """
    if not prior or doc.coding:
        return {}
    try:
        group, attempts = _interrupted_session(agent, prior)
        packet = facts.batches(grid, effort=effort_of(agent))[group]
        if attempts[0]["request"] != digest(facts.audit_prompt(packet)):
            return {}
        row = prompts.parse(attempts[-1]["result"], reviewing=True)
        audit = facts.assessments(doc, packet, row)
        doubts = {
            k: audit[k]["issues"] for k in packet["questions"] if audit[k]["issues"]
        }
        return doubts if sources.safe_material(doubts) else {}
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        return {}


def with_pending(grid, pending):
    if not pending:
        return grid
    questions = dict(grid["questions"])
    if (
        "controls" in grid
        or not isinstance(pending, dict)
        or not sources.safe_material(pending)
    ):
        raise ValueError("无效的待复核记录")
    for key, issues in pending.items():
        sheet = questions[key]
        if (
            not isinstance(issues, dict)
            or not issues
            or set(issues) - (set(facts.review_targets(sheet)) | {"first"})
            or any(
                not isinstance(v, str) or not v.strip() or len(v) > 1600
                for v in issues.values()
            )
        ):
            raise ValueError("疑点与待核对的小问或材料不符")
        questions[key] = dict(sheet, check_again=issues)
    return dict(grid, questions=questions)


def final_files(doc, review):
    keys = {ref for q in doc.questions for mark in q.marks for ref in mark.refs}
    return {doc.sources[key].path for key in keys.union(review["refs"])}


def inspect(agent, doc, behavior, packet):
    """A rejected evidence sheet can request changes but never create a pass."""
    data = agent.inputs.data
    if compact.enabled(data):
        return compact.inspect(agent, doc, behavior)
    solve = read(
        agent,
        "solve",
        facts.solve_prompt(doc),
        lambda row: facts.solutions(doc, agent.inputs.files, row),
        facts.solution_files,
    )
    base = review_grid(data, doc, behavior, solve["result"])
    checkpoint = agent.inputs.checkpoint
    pending = dict(checkpoint.get("pending_audit") or {})
    extra = pending_questions(
        agent, doc, with_pending(base, pending), checkpoint.get("interrupted_audit")
    )
    for name, issues in extra.items():
        pending[name] = {**issues, **pending.get(name, {})}
    grid = with_pending(base, pending)
    proof = dict(solve=solve, grid_hash=digest(grid))
    if pending:
        agent.lease.save(pending_audit=pending)
        proof["pending_audit"] = pending
    groups = facts.batches(grid, effort=effort_of(agent))
    agent.lease.review_groups = {
        key: "、".join(q.removeprefix("q") for q in group["questions"])
        for key, group in groups.items()
    }
    for key, group in groups.items():
        try:
            proof[key] = read(
                agent,
                key,
                facts.audit_prompt(group),
                lambda row, g=group: facts.assessments(doc, g, row),
                lambda row, g=group: facts.audit_files(g),
            )
        except Rejected as exc:
            if (
                exc.code != "PROPOSAL_FORMAT"
                or grid.get("policy") != "material-v1"
                or doc.coding
            ):
                raise
            blocked = partial_objections(agent, doc, key, group)
            separate(
                data,
                behavior,
                proof,
                None,
                interrupted=agent.journal[key] if blocked else None,
            )
            for name, earlier in groups.items():
                if name in proof:
                    blocked.update(facts.objections(earlier, proof[name]["result"]))
            if not blocked or not sources.safe_material(blocked):
                raise
            agent.lease.step("explanation")
            agent.lease.save(review_objections=blocked)
            raise Rejected(
                "MATERIALS", "逐项审核已发现具体问题，修订后须重新核对。"
            ) from None
    audit = assessments(grid, proof)
    separate(data, behavior, proof, None)
    table = presentation(doc, grid, proof)
    blocked = facts.objections(grid, audit)
    if blocked:
        issues = [reason for rows in blocked.values() for reason in rows]
        review = dict(
            verdict="需核实",
            conclusion="逐项核对时发现以下问题，须先修订再进行整题终审。",
            fields=[],
            refs=[],
            issues=issues,
            targets=blocked,
        )
        return proof, table, review, None
    pair, expected = facts.pair(grid, audit)
    inputs = {**packet, "pair": pair} if pair else packet
    review, receipt = agent.ask(
        "final",
        "final",
        prompts.review_prompt(data, "final", inputs),
        lambda row: facts.final_review(row, doc, data, expected),
        lambda row: final_files(doc, row),
    )
    separate(data, behavior, proof, receipt)
    if (
        expected
        and review["verdict"] == "通过"
        and review["contrast"]["equivalent"] != expected
    ):
        agent.lease.save(contrast_disagreement=review["contrast"])
        raise Rejected(
            "CONTRAST",
            "两位审核者未能独立区分等义答案与易错答案。请重新核验评分依据，尚未开始试考。",
        )
    return proof, table, review, receipt


def verify(material, doc, evidence):
    """All new approvals require a complete chain. Published legacy rows stay immutable."""
    try:
        data = material.data
        proof = evidence["checks"]
        behavior = evidence["behavior"]
        public = evidence["public"]
        review = public["review"]
        from app.authoring import native, observed_claims
        from app.authoring.images import files_hash

        for q in doc.questions:
            for case in q.checks:
                if isinstance(case, native.PythonCase):
                    row = next(
                        (
                            r
                            for r in behavior["results"]["checks"]
                            if r["key"] == case.key
                        ),
                        None,
                    )
                    if (
                        not row
                        or row.get("source") != digest(files_hash(material.files))
                        or row.get("visits") != behavior["execution"].get(case.key)
                    ):
                        raise ValueError("Python 实测证据与当前源码或复测记录不符")
                    native.check_visits(case, material.files, row["visits"])
                    native.check_origins(case, row)
        if observed_claims.conflicts(
            doc.model_dump(mode="json"), behavior.get("results") or {}
        ):
            raise ValueError("题稿与实测表达式的值冲突")
        if proof.get("protocol") == incremental.PROTOCOL:
            return incremental.verify(material, doc, evidence)
        if proof.get("protocol") == compact.PROTOCOL:
            return compact.verify(material, doc, evidence)
        context = context_hash(material.source, data["skill"])
        profile = evidence.get("model_profile") or {}
        for field in ("blind", "reconciliation_receipt"):
            if (
                profile
                and field in behavior
                and not catalog.bound_receipt(
                    evidence,
                    behavior[field],
                    reviewer=field == "reconciliation_receipt",
                )
            ):
                raise ValueError("验证模型与回执不符")
        answers = checked_read(
            proof["solve"],
            context,
            profile.get("model", MODEL),
            facts.solve_prompt(doc),
            lambda row: facts.solutions(doc, material.files, row),
            facts.solution_files,
            effort=profile.get("effort"),
        )
        grid = with_pending(
            review_grid(data, doc, behavior, answers), proof.get("pending_audit")
        )
        for key, group in review_groups(grid, proof).items():
            checked_read(
                proof[key],
                context,
                profile.get("audit_model", proof[key]["receipt"]["model"]),
                facts.audit_prompt(group),
                lambda row, g=group: facts.assessments(doc, g, row),
                lambda row, g=group: facts.audit_files(g),
                effort=profile.get("effort"),
            )
        audit = assessments(grid, proof)
        if (
            facts.objections(grid, audit)
            or proof["grid_hash"] != digest(grid)
            or digest(presentation(doc, grid, proof)) != digest(public["verification"])
            or review["verdict"] != "通过"
        ):
            raise ValueError("尚有未核实的事实")
        separate(data, behavior, proof, evidence["review_receipt"])
        pair, expected = facts.pair(grid, audit)
        if expected and review["contrast"]["equivalent"] != expected:
            raise ValueError("对照核验未通过")
        packet = {k: public[k] for k in ("behavior", "phases", "source_citations")}
        if pair:
            packet["pair"] = pair
        receipt = evidence["review_receipt"]
        require_tools(receipt["tools"], final_files(doc, review))
        if (
            not catalog.bound_receipt(evidence, receipt)
            or receipt["input_hash"]
            != digest(prompts.review_prompt(data, "final", packet))
            or receipt["output_hash"]
            != digest(facts.final_review(review, doc, data, expected))
            or digest(public["behavior"])
            != digest(
                {
                    k: v
                    for k, v in behavior.items()
                    if k not in ("blind", "reconciliation_receipt")
                }
            )
        ):
            raise ValueError("终审与材料不一致")
        return facts.contrast(doc, audit) if expected else None
    except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        raise Rejected(
            "MATERIALS", "这份验证缺少有效的逐问核对记录，请重新验证并确认当前版本。"
        ) from exc
