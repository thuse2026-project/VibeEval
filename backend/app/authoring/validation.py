"""Evidence gate. Only an exact, independently reviewed revision can be tried."""

import re
import time

from app.admin.authoring_package import PackageError, question_version_id, read_package
from app.authoring import compiler, images, prompts, records, verification
from app.authoring.draft import Draft
from app.authoring.jobs import Rejected
from app.authoring.opencode import RunError
from app.db.models import AuthoringProof
from app.exam_flow.types import digest
from app.grading import python_scenarios as scenarios


def workspace(material):
    data = material.data
    doc = Draft.model_validate(data["document"])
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


def verify_behavior(agent, compiled, files):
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
    assessment, receipt = agent.ask(
        "blind",
        "blind",
        prompts.predict_prompt(
            checks, retry=bool(agent.inputs.checkpoint.get("cycle"))
        ),
        lambda row: prompts.blind_results(checks, files, row),
        lambda row: {v["citation"]["path"] for v in row.values()},
    )
    predictions = {k: v["outputs"] for k, v in assessment.items()}
    receipt["citations"] = {
        k: {"citation": v["citation"], "basis": v["basis"]}
        for k, v in assessment.items()
    }
    lease.step("observe")
    report = verification.observations(
        checks, files, compiled.spec.image_ref, agent.cfg.docker_url
    )
    lease.save(observations=report, predictions=predictions, blind=receipt)
    try:
        issues = verification.revision_issues(doc, report, predictions)
    except ValueError as exc:
        raise Rejected("DISAGREEMENT", str(exc)) from None
    if issues:
        detail = "\n".join(issue["message"] for issue in issues)
        raise Rejected("DISAGREEMENT", detail[:1600])
    return {
        "mode": "observations",
        "results": report,
        "predictions": predictions,
        "blind": receipt,
    }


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
    doc, files = workspace(subject)
    checkpoint = subject.checkpoint
    image = checkpoint.get("image")
    if not image:
        image = images.create_image(
            cfg.sandbox, cfg.base, files, data["scope"]["writable"]
        )
        lease.save(image=image)
    if cfg.sandbox.images.get(image).id != image:
        raise RunError("IMAGE_MISMATCH")
    compiled = compile_version(doc, subject, files, image)
    behavior = verify_behavior(agent, compiled, files)
    citations = compiled.release["source"]["citations"]
    packet = dict(
        behavior={k: v for k, v in behavior.items() if k != "blind"},
        phases=prompts.timing(doc.kind),
        source_citations=citations,
    )
    review, receipt = agent.ask(
        "final",
        "final",
        prompts.review_prompt(data, "final", packet),
        lambda row: prompts.review(row, doc.kind, doc.sources, "final"),
        lambda row: {doc.sources[key].path for key in row["refs"]},
    )
    if receipt["session_hash"] in {
        data[k]["session_hash"] for k in ("author_receipt", "plan_receipt")
    } | {data["preliminary"]["receipt"]["session_hash"]}:
        raise RunError("REVIEW_REQUIRED")
    public = dict(
        **packet,
        review=review,
        release_hash=digest(compiled.release),
        image=image,
        reviewer=receipt["session_hash"],
        revision=lease.revision,
    )
    raw = None
    if review["verdict"] == "通过":
        lease.step("package")
        summary = "\n\n".join(
            [
                "起草前独立审核通过。" + data["preliminary"]["conclusion"],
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
        public=public,
        review_receipt=receipt,
        behavior=behavior,
        draft=lease.digest,
        preliminary=digest(data["preliminary"]),
        decision=digest(data["decision"]),
    )
    with lease.transaction() as (db, job, draft):
        proof(db, lease, "validation", evidence, raw)
        draft.status = "review" if raw else "blocked"
        draft.updated_at = int(time.time())
        lease.complete(db, job)
        if review["verdict"] == "需核实" and job.checkpoint.get("auto_repair"):
            numbers = set(re.findall(r"第\s*([1-5])\s*问", " ".join(review["issues"])))
            target = int(next(iter(numbers))) if len(numbers) == 1 else None
            if target and target > len(doc.questions):
                target = None
            records.follow_up(db, draft, job, "draft", question=target, feedback=review)
