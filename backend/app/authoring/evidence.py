"""Worker-side proof construction and re-verification before a paid trial."""

from app.authoring import facts, prompts
from app.authoring.agent import require_tools
from app.authoring.jobs import Rejected
from app.authoring.opencode import MODEL, MODELS, RunError
from app.exam_flow.types import digest


def context_hash(source, skill):
    return digest([facts.PROTOCOL, source, skill])


def checked_read(entry, context, model, prompt, validate, paths):
    receipt = entry["receipt"]
    result = validate(entry["result"])
    require_tools(receipt["tools"], paths(result))
    if (
        model not in MODELS
        or receipt["model"] != model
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
            checked_read(item, context, model, prompt, validate, paths)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            pass
        else:
            agent.lease.step("reuse_" + key, model=model)
            saved = {**item, "reused_from": prior["job"]}
            agent.lease.save(**{key + "_read": saved})
            return saved
    result, receipt = agent.ask(key, key, prompt, validate, paths)
    entry = dict(context=context, result=result, receipt=receipt)
    checked_read(entry, context, model, prompt, validate, paths)
    agent.lease.save(**{key + "_read": entry})
    return entry


def separate(data, behavior, proof, final):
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
        *(proof[k]["receipt"]["session_hash"] for k in ("solve", "audit")),
        *([final["session_hash"]] if final else []),
    ]
    if (
        not all(sessions)
        or len(set(sessions)) != len(sessions)
        or data["plan_receipt"]["session_hash"] in sessions[1:]
    ):
        raise RunError("REVIEW_REQUIRED")


def presentation(doc, grid, proof):
    contrast = proof["audit"]["result"].get("probe")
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
        models={k: proof[k]["receipt"]["model"] for k in ("solve", "audit")},
        reused=[k for k in ("solve", "audit") if proof[k].get("reused_from")],
        questions=facts.summarize(
            doc, grid, proof["solve"]["result"], proof["audit"]["result"]
        ),
    )


def inspect(agent, doc, behavior, packet):
    """A rejected evidence sheet can request changes but never create a pass."""
    data = agent.inputs.data
    solve = read(
        agent,
        "solve",
        facts.solve_prompt(doc),
        lambda row: facts.solutions(doc, agent.inputs.files, row),
        facts.solution_files,
    )
    grid = facts.facts(doc, behavior, solve["result"])
    audit = read(
        agent,
        "audit",
        facts.audit_prompt(grid),
        lambda row: facts.assessments(doc, grid, row),
        lambda row: facts.audit_files(grid),
    )
    proof = dict(solve=solve, audit=audit, grid_hash=digest(grid))
    separate(data, behavior, proof, None)
    table = presentation(doc, grid, proof)
    blocked = facts.objections(grid, audit["result"])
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
    pair, expected = facts.pair(grid, audit["result"])
    inputs = {**packet, "pair": pair} if pair else packet
    review, receipt = agent.ask(
        "final",
        "final",
        prompts.review_prompt(data, "final", inputs),
        lambda row: facts.final_review(row, doc, data, expected),
        lambda row: {doc.sources[key].path for key in row["refs"]},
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
        context = context_hash(material.source, data["skill"])
        answers = checked_read(
            proof["solve"],
            context,
            MODEL,
            facts.solve_prompt(doc),
            lambda row: facts.solutions(doc, material.files, row),
            facts.solution_files,
        )
        grid = facts.facts(doc, behavior, answers)
        audit = checked_read(
            proof["audit"],
            context,
            proof["audit"]["receipt"]["model"],
            facts.audit_prompt(grid),
            lambda row: facts.assessments(doc, grid, row),
            lambda row: facts.audit_files(grid),
        )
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
        require_tools(
            receipt["tools"], {doc.sources[key].path for key in review["refs"]}
        )
        if (
            receipt["model"] != MODEL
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
