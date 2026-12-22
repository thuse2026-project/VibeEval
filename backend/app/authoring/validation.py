"""Evidence gate. Only an exact, independently reviewed revision can be tried."""

import time

from app.admin.authoring_package import PackageError, question_version_id, read_package
from app.authoring import (
    alignment,
    compact,
    compiler,
    constraints,
    examples,
    execution,
    images,
    incremental,
    prompts,
    records,
    revisions,
    sources,
    transitions,
    verification,
)
from app.authoring import (
    evidence as gate,
)
from app.authoring.agent import effort_of, require_tools
from app.authoring.draft import Draft
from app.authoring.jobs import Rejected
from app.authoring.opencode import MODEL, RunError
from app.db.models import AuthoringProof
from app.exam_flow.types import digest
from app.grading import python_scenarios as scenarios


def workspace(material):
    data = material.data
    doc = Draft.model_validate(data["document"])
    try:
        prompts.require_coverage(data, doc, material.files)
    except ValueError as exc:
        raise Rejected("MATERIALS", str(exc)) from None
    if (
        doc.kind != data["kind"]
        or data["proposal"]["id"] != data["decision"]["id"]
        or data.get("preliminary", {}).get("verdict") != "通过"
        or data["preliminary"]["decision"] != data["decision"]["id"]
    ):
        raise RunError("REVIEW_REQUIRED")
    if doc.kind == "code_review" and not doc.questions[0].findings:
        raise Rejected("MATERIALS", "请为审阅报告填写结构化试考发现")
    if doc.kind != "code_review" and any(not q.sample for q in doc.questions):
        raise Rejected("MATERIALS", "请为每问提供一份独立的试考答案")
    if any("/job/" in t for t in [doc.first, *(q.body for q in doc.questions)]):
        raise Rejected("MATERIALS", "请把命题环境内部路径替换为考生工作区的相对路径")
    files = dict(material.files)
    if doc.coding:
        if scenarios.PUBLIC_PATH in files:
            raise RunError("PUBLIC_PATH")
        files[scenarios.PUBLIC_PATH] = scenarios.public_script(doc.tests)
        if (
            material.reference
            and data["variants"].get("reference") != material.reference
        ):
            raise Rejected(
                "REFERENCE_CHANGED",
                "历史修复对照已固定。如需更换，请更改版本并重新确认范围。",
            )
        for q, key in zip(doc.questions, ("check", "coverage"), strict=True):
            if not any(mark.key == key and mark.evidence_required for mark in q.marks):
                raise Rejected(
                    "EVIDENCE_REQUIRED",
                    "冻结问答需要核对本人操作或冻结源码的证据评分项 " + key,
                )
    images.validate_files(files, data["scope"]["writable"])
    return doc, files


def compile_version(doc, material, files, image):
    scope = material.data["scope"]
    controls = {
        name: digest(images.files_hash(changes))
        for name, changes in material.data["variants"].items()
    }
    return compiler.compile_draft(
        doc,
        scope["repository"],
        scope["version"],
        images.specification(image, files, scope["writable"]),
        files,
        control_hashes=controls,
    )


def repeat_checks(agent, compiled, files, issues, report, *, replays=None):
    lease = agent.lease
    lease.step("repeat")
    keys = {issue["key"] for issue in issues}
    cases = [c for q in compiled.draft.questions for c in q.checks if c.key in keys]
    measured = {r["key"]: r["actual"] for r in report["checks"] if r["key"] in keys}
    try:
        # Native evidence was obtained by running a second disposable guest in
        # this very validation. Never accept a cached model or client report.
        replays = replays or {}
        missing = [c for c in cases if c.key not in replays]
        if not replays:
            repeat = verification.observations(
                cases,
                files,
                compiled.spec.image_ref,
                agent.cfg.docker_url,
                guard=lease.check,
            )
        else:
            runs = dict(replays)
            if missing:
                fresh = verification.observations(
                    missing,
                    files,
                    compiled.spec.image_ref,
                    agent.cfg.docker_url,
                    guard=lease.check,
                )
                list(verification.measured(missing, fresh))
                runs.update({r["key"]: r for r in fresh["checks"]})
            repeat = {"status": "completed", "checks": [runs[c.key] for c in cases]}
        lease.save(repeat=repeat)
        repeated = {
            c.key: actual for c, actual, _ in verification.measured(cases, repeat)
        }
        if scenarios.encode(repeated) != scenarios.encode(measured):
            raise ValueError("different observation")
    except ValueError:
        raise Rejected(
            "UNSTABLE_CHECK", "两次实测结果不一致或不完整，请核对用例及其运行条件。"
        ) from None
    if not sources.safe_material(measured):
        raise RunError("UNSAFE_OUTPUT")
    return cases, measured, repeat


def _reparse_resolution(prior, cases, files, prompt, measured, model, effort):
    """Only recover complete, unanimous records rejected at the format gate.

    A doubt or disagreement anywhere in the original transcript disqualifies
    the entire recovery. No selection or blending of model replies.
    """
    turns = prior["transcripts"]
    if not 1 <= len(turns) <= 3:
        return None
    first = turns[0]
    if not first["scope"] or not first["session"] or first["request"] != digest(prompt):
        return None
    tools = []
    for turn in turns:
        if (
            turn["model"] != model
            or turn.get("effort", "none") != effort
            or turn["role"] != "reconcile"
            or turn["scope"] != first["scope"]
            or turn["session"] != first["session"]
        ):
            return None
        row = prompts.parse(turn["result"], reconciliation=True)
        findings = prompts.reconcile_results(cases, files, row)
        if any(finding["verdict"] != "已解释" for finding in findings.values()):
            return None
        prompts.check_explanation(cases, findings, measured)
        tools.extend(turn["tools"])
        require_tools(tools, {v["citation"]["path"] for v in findings.values()})
    return {
        "job": prior["job"],
        "image": prior["image"],
        "findings": findings,
        "receipt": dict(
            model=model,
            effort=effort,
            tools=tools,
            input_hash=first["request"],
            output_hash=digest(findings),
            session_hash=digest([first["scope"], first["session"]]),
            reparsed=digest(turns),
        ),
    }


def prior_resolution(
    cases, files, prompt, prior, blind, image, measured, *, model=MODEL, effort="none"
):
    """Bind a completed second reading to the exact blind read and fresh reruns."""
    if not prior:
        return None
    try:
        if "transcripts" in prior:
            prior = _reparse_resolution(
                prior, cases, files, prompt, measured, model, effort
            )
            if not prior:
                return None
        receipt = prior["receipt"]
        if (
            not prior["job"]
            or receipt.get("model", MODEL) != model
            or receipt.get("effort", "none") != effort
            or prior["job"] != blind.get("reused_from")
            or prior["image"] != image
            or not receipt["session_hash"]
            or receipt["session_hash"] == blind["session_hash"]
            or receipt["input_hash"] != digest(prompt)
            or set(prior["findings"]) != {case.key for case in cases}
        ):
            return None
        row = {}
        for i, case in enumerate(cases, 1):
            finding = prior["findings"][case.key]
            if finding["verdict"] != "已解释" or scenarios.encode(
                finding["outputs"]
            ) != scenarios.encode(measured[case.key]):
                return None
            row[f"case{i}"] = {
                "outputs": finding["outputs"],
                "evidence": finding["citation"],
                "basis": finding["basis"],
                "verdict": finding["verdict"],
            }
        result = prompts.reconcile_results(cases, files, row)
        require_tools(
            receipt["tools"], {v["citation"]["path"] for v in result.values()}
        )
        if digest(result) == receipt["output_hash"]:
            return result, {**receipt, "reused_from": prior["job"]}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return None


def reconcile(agent, compiled, files, issues, behavior, *, replays=None):
    """Resolve prediction errors without granting any permission to edit."""
    lease = agent.lease
    cases, measured, repeat = repeat_checks(
        agent, compiled, files, issues, behavior["results"], replays=replays
    )
    prompt = prompts.reconcile_prompt(
        cases,
        behavior["predictions"],
        measured,
        traces=behavior.get("transitions"),
        witness=behavior.get("execution"),
    )
    prior = None
    if behavior["blind"].get("reused_from"):
        prior = prior_resolution(
            cases,
            files,
            prompt,
            agent.inputs.checkpoint.get("prior_resolution"),
            behavior["blind"],
            compiled.spec.image_ref,
            measured,
            model=agent.model_for("reconcile"),
            effort=effort_of(agent),
        )
    if prior:
        lease.step("reuse_reconciliation")
    checked = False

    def read(row):
        nonlocal checked
        # Within the existing turn budget, allow one correction of an
        # internally contradictory report. Keep a repeated mismatch as
        # evidence so the independent gate below can block delivery.
        result = prompts.reconcile_results(
            cases, files, row, predictions=behavior["predictions"], measured=measured
        )
        if not checked:
            checked = True
            prompts.check_explanation(cases, result, measured)
        return result

    findings, receipt = prior or agent.ask(
        "reconcile",
        "reconcile",
        prompt,
        read,
        lambda row: {v["citation"]["path"] for v in row.values()},
    )
    lease.save(reconciliation=findings, reconciliation_receipt=receipt)
    if receipt["session_hash"] == behavior["blind"]["session_hash"]:
        raise RunError("REVIEW_REQUIRED")
    unresolved = []
    for issue in issues:
        key = issue["key"]
        finding = findings[key]
        if finding["verdict"] != "已解释" or scenarios.encode(
            finding["outputs"]
        ) != scenarios.encode(measured[key]):
            unresolved.append(f"第 {issue['question']} 问 · {key}：{finding['basis']}")
    if unresolved:
        raise Rejected("UNRESOLVED_CHECK", "\n".join(unresolved)[:1600])
    # Keep the unmodified prediction, both run reports and the second reader's
    # evidence separately. Never present the correction as a blind prediction.
    behavior["repeat"] = repeat
    behavior["reconciliation"] = findings
    behavior["reconciliation_receipt"] = receipt


def prior_prediction(checks, files, prompt, prior, *, effort="none", model=MODEL):
    """Only replay a complete, sealed read of this exact blind prompt."""
    if not prior:
        return None
    try:
        receipt = prior["receipt"]
        if (
            not receipt["session_hash"]
            or receipt["input_hash"] != digest(prompt)
            or receipt.get("model", MODEL) != model
            or receipt.get("effort", "none") != effort
        ):
            return None
        row = {
            f"case{i}": {
                "outputs": prior["predictions"][c.key],
                "evidence": receipt["citations"][c.key]["citation"],
                "basis": receipt["citations"][c.key]["basis"],
            }
            for i, c in enumerate(checks, 1)
        }
        result = prompts.blind_results(checks, files, row)
        require_tools(
            receipt["tools"], {v["citation"]["path"] for v in result.values()}
        )
        if digest(result) == receipt["output_hash"]:
            return result, {**receipt, "reused_from": prior["job"]}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return None


def verify_behavior(agent, compiled, files, *, prior=None):
    lease = agent.lease
    doc = compiled.draft
    if doc.coding:
        lease.step("controls")
        try:
            report = verification.controls(
                compiled, files, agent.inputs.data["variants"], agent.cfg.docker_url
            )
        except ValueError as exc:
            raise Rejected(
                "CONTROLS",
                "请核对基线、部分实现、参考实现和回归预期。" + str(exc)[:1450],
            ) from None
        return {
            "mode": "controls",
            "results": report,
            "order": ["baseline", "partial", "reference"],
            "hashes": compiled.release["controls"],
            "source": compiled.release["source"]["commit"],
            "public_test": {
                "path": scenarios.PUBLIC_PATH,
                "sha256": compiled.release["source"]["files"][scenarios.PUBLIC_PATH],
                "cases": [c.key for c in doc.tests.criteria if c.public],
            },
            "objective_hash": compiled.release["objective_sha256"],
        }
    checks = [case for q in doc.questions for case in q.checks]
    if not checks:
        return {
            "mode": "static",
            "note": "本题没有可执行检查，仅核对源码引文与独立评审。请人工逐项核实静态结论。",
        }
    # Execute first. A demonstrably wrong answer needs a correction, not
    # a paid prediction about the discarded draft. The reader gets only
    # anonymous operations in a separate session, never this measurement.
    lease.step("observe")
    try:
        cached = incremental.reusable_cases(prior, checks, files)
        pending = [c for c in checks if c.key not in cached]
        report = (
            verification.observations(
                pending,
                files,
                compiled.spec.image_ref,
                agent.cfg.docker_url,
                guard=lease.check,
            )
            if pending
            else {"status": "completed", "checks": []}
        )
        if cached:
            by_key = {**cached, **{row["key"]: row for row in report["checks"]}}
            report["checks"] = [by_key[c.key] for c in checks]
            lease.save(reused_cases=sorted(cached))
        wrong = verification.revision_issues(doc, report, None, before_blind=True)
    except verification.InvalidCheck as exc:
        raise Rejected("MATERIALS", str(exc)) from None
    except ValueError:
        raise RunError("RUNTIME") from None
    lease.save(observations=report)
    from app.authoring import observed_claims

    mismatch = observed_claims.conflicts(doc.model_dump(mode="json"), report)
    if not wrong and mismatch:
        lease.step("explanation")
        lease.save(explanation_conflicts=mismatch)
        raise Rejected("MATERIALS", "\n".join(mismatch.values())[:1600])
    if wrong:
        repeat_checks(agent, compiled, files, wrong, report)
        lease.save(before_blind=True)
        raise Rejected("DISAGREEMENT", "\n".join(v["message"] for v in wrong)[:1600])
    traces = {}
    if doc.kind == "repository_understanding":
        prepared = agent.inputs.data.get("preparation") or {}
        measured = {row["key"]: row["actual"] for row in report["checks"]}
        if (
            prepared.get("transition_driver") == digest(transitions.DRIVER)
            and prepared.get("image") == compiled.spec.image_ref
        ):
            # validate() already bound every prepared call to this revision.
            traces = {
                k: v
                for k, v in prepared.get("transitions", {}).items()
                if k in measured
                and scenarios.encode(measured[k])
                == scenarios.encode(prepared["actual"].get(k))
            }
        else:
            traces = transitions.collect(
                checks,
                measured,
                files,
                compiled.spec.image_ref,
                agent.cfg.docker_url,
                lease.check,
            )
        conflicts = prompts.verified_conflicts(
            agent.inputs.data, doc.model_dump(mode="json"), files, traces
        )
        if conflicts:
            lease.step("explanation")
            lease.save(explanation_conflicts=conflicts, transitions=traces)
            raise Rejected("MATERIALS", "\n".join(conflicts.values())[:1600])
    lease.step("execution")
    replays = {}
    try:
        witness = {key: row["visits"] for key, row in cached.items()}
        if pending:
            witness.update(
                execution.collect(
                    pending,
                    {
                        **report,
                        "checks": [
                            r for r in report["checks"] if r["key"] not in cached
                        ],
                    },
                    files,
                    compiled.spec.image_ref,
                    agent.cfg.docker_url,
                    lease.check,
                    replays=replays,
                )
            )
    except ValueError as exc:
        raise RunError("RUNTIME") from exc
    if compact.enabled(agent.inputs.data):
        behavior = dict(
            mode="observations",
            execution=witness,
            execution_driver=digest(execution.DRIVER),
            results=report,
        )
        if cached:
            behavior["reused_cases"] = sorted(cached)
        if traces:
            behavior.update(
                transitions=traces, transition_driver=digest(transitions.DRIVER)
            )
        return behavior
    checkpoint = agent.inputs.checkpoint
    prompt = prompts.predict_prompt(checks, retry=bool(checkpoint.get("cycle")))
    prior = prior_prediction(
        checks,
        files,
        prompt,
        checkpoint.get("prior_blind"),
        effort=effort_of(agent),
        model=(checkpoint.get("profile") or {}).get("model", MODEL),
    )
    if prior:
        lease.step("reuse_blind")
    assessment, receipt = prior or agent.ask(
        "blind",
        "blind",
        prompt,
        lambda row: prompts.blind_results(checks, files, row),
        lambda row: {v["citation"]["path"] for v in row.values()},
    )
    predictions = {k: v["outputs"] for k, v in assessment.items()}
    receipt["citations"] = {
        k: {"citation": v["citation"], "basis": v["basis"]}
        for k, v in assessment.items()
    }
    lease.save(predictions=predictions, blind=receipt)
    try:
        issues = verification.revision_issues(doc, report, predictions)
    except ValueError as exc:
        raise Rejected("DISAGREEMENT", str(exc)) from None
    if any(issue["revise"] for issue in issues):
        detail = "\n".join(issue["message"] for issue in issues)
        raise Rejected("DISAGREEMENT", detail[:1600])
    behavior = {
        "mode": "observations",
        "execution": witness,
        "execution_driver": digest(execution.DRIVER),
        "results": report,
        "predictions": predictions,
        "blind": receipt,
    }
    if traces:
        behavior["transitions"] = traces
        behavior["transition_driver"] = digest(transitions.DRIVER)
    if issues:
        reconcile(agent, compiled, files, issues, behavior, replays=replays)
    return behavior


def proof(db, lease, role, evidence, raw=None):
    row = AuthoringProof(
        job_id=lease.id,
        task_id=lease.task,
        item_key=lease.item,
        revision=lease.revision,
        digest=lease.digest,
        role=role,
        evidence_hash=digest(evidence),
        evidence=evidence,
        package=raw,
        created_at=int(time.time()),
    )
    db.add(row)
    return row


def validate(agent):
    lease = agent.lease
    cfg = agent.cfg
    subject = agent.inputs
    data = subject.data
    lease.step("snapshot")
    # A saved or manually edited document may predate a new check. Give the
    # editor all affected questions together, before spending calls on it.
    limits = constraints.input_limits(data)
    interrupted = (
        None if compact.enabled(data) else subject.checkpoint.get("interrupted_audit")
    )
    if limits or interrupted or data.get("kind") == "repository_understanding":
        existing = Draft.model_validate(data["document"])
        conflicts = constraints.input_conflicts(existing, limits)
        conflicts.update(alignment.input_conflicts(existing))
        conflicts.update(
            constraints.comparison_conflicts(
                subject.checkpoint.get("approved_brief"), data["document"]
            )
        )
        objections = gate.interrupted_objections(agent, existing, interrupted)
        if conflicts or objections:
            lease.step("explanation")
            lease.save(explanation_conflicts=conflicts, review_objections=objections)
            reasons = list(conflicts.values()) + [
                s for issues in objections.values() for s in issues
            ]
            raise Rejected("MATERIALS", "\n".join(reasons)[:1600])
    doc, files = workspace(subject)
    checkpoint = subject.checkpoint
    prepared = data.get("preparation")
    if prepared and not examples.matches(prepared, doc, agent):
        raise RunError("CHECKPOINT_MISMATCH")
    image = checkpoint.get("image")
    if prepared and not image:
        image = prepared["image"]
        lease.save(
            image=image,
            image_binding=images.image_binding(
                image, cfg.base, files, data["scope"]["writable"]
            ),
        )
    if not image:
        writable = data["scope"]["writable"]
        if checkpoint.get("resumed_from") or checkpoint.get("previous_image"):
            image = images.resumed_image(
                cfg.sandbox,
                checkpoint.get("resume_image") or checkpoint.get("previous_image"),
                cfg.base,
                files,
                writable,
            )
        if not image:
            image = images.create_image(cfg.sandbox, cfg.base, files, writable)
        lease.save(
            image=image,
            image_binding=images.image_binding(image, cfg.base, files, writable),
        )
    if cfg.sandbox.images.get(image).id != image:
        raise RunError("IMAGE_MISMATCH")
    compiled = compile_version(doc, subject, files, image)
    prior = incremental.previous(agent, image) if compact.enabled(data) else None
    behavior = verify_behavior(agent, compiled, files, prior=prior)
    if prepared:
        behavior["initial_expectations"] = {
            row["key"]: row["expected"]
            for group in prepared["cases"].values()
            for row in group
            if row["key"] not in prepared.get("measured_baselines", ())
        }
    citations = compiled.release["source"]["citations"]
    packet = dict(
        behavior={
            k: v
            for k, v in behavior.items()
            if k not in ("blind", "reconciliation_receipt")
        },
        phases=prompts.timing(doc.kind),
        source_citations=citations,
    )
    if compact.enabled(data):
        checks, table, review, receipt = incremental.inspect(
            agent, doc, behavior, image, prior
        )
    else:
        checks, table, review, receipt = gate.inspect(agent, doc, behavior, packet)
    public = dict(
        **packet,
        **({"answer_passages": True} if doc.kind == "repository_understanding" else {}),
        review=review,
        release_hash=digest(compiled.release),
        image=image,
        verification=table,
        reviewer=(receipt or checks["audit"]["receipt"])["session_hash"],
        revision=lease.revision,
    )
    raw = None
    if review["verdict"] == "通过":
        conflicts = prompts.delivery_conflicts(data["document"])
        if conflicts:
            lease.step("permissions")
            raise Rejected(
                "MATERIALS", "；".join(f"{k} {v}" for k, v in conflicts.items())
            )
        lease.step("package")
        summary = "\n\n".join(
            [
                (
                    "起草前平台检查。"
                    if data["preliminary"].get("method") == "platform"
                    else "起草前独立审核通过。"
                )
                + data["preliminary"]["conclusion"],
                (
                    "独立审阅与实测记录 "
                    if compact.enabled(data)
                    else "独立解题与逐项核验记录 "
                )
                + checks["grid_hash"],
                "交付前独立审核通过。" + review["conclusion"],
                "验证方式 " + behavior["mode"] + " · 回执摘要 " + digest(packet),
                "候选版本摘要 " + digest(compiled.release),
            ]
        )
        try:
            raw = compiler.pack(compiled, lease.task, lease.item, summary)
            _, fingerprint = read_package(raw)
        except (ValueError, PackageError) as exc:
            raise Rejected(
                "PACKAGE", "原 Skill 打包或读取失败，请检查文档结构。" + str(exc)[:180]
            ) from None
        public.update(
            question_version_id=question_version_id(fingerprint),
            checksum=compiler.sha(raw),
            fingerprint=fingerprint,
        )
    evidence = dict(
        checks=checks,
        public=public,
        review_receipt=receipt,
        behavior=behavior,
        draft=lease.digest,
        preliminary=digest(data["preliminary"]),
        decision=digest(data["decision"]),
    )
    if checkpoint.get("profile"):
        evidence["model_profile"] = checkpoint["profile"]
    if raw:
        gate.verify(subject, doc, evidence)
    with lease.transaction() as (db, job, draft):
        proof(db, lease, "validation", evidence, raw)
        draft.status = "review" if raw else "blocked"
        draft.updated_at = int(time.time())
        lease.complete(db, job)
        if review["verdict"] == "需核实" and job.checkpoint.get("auto_repair"):
            numbers = revisions.review_targets(data["document"], review)
            target = (
                int(next(iter(numbers))[1:])
                if len(numbers) == 1 and "first" not in numbers
                else None
            )
            records.follow_up(
                db,
                draft,
                job,
                "draft",
                question=target,
                feedback=records.edit_feedback(public),
            )
