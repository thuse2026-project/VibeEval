"""Final examiner authorization, isolated exam and atomic promotion of one seal."""

import json
import os
import time
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

from app.admin import authoring
from app.admin.authoring_package import question_version_id, read_package
from app.admin.paper_binding import PaperBindingError
from app.authoring import certificate, compiler, prompts, records, trial, validation
from app.authoring import evidence as gate
from app.authoring.jobs import Rejected
from app.authoring.opencode import RunError
from app.db.models import (
    AuthoringItem,
    AuthoringRelease,
    AuthoringRun,
    PaperVersionBinding,
)
from app.exam_flow.types import digest
from app.stage_resources.sandbox import StageSandboxAdapter


def approval(db, draft, job):
    checked = records.proof_for(db, draft, "validation")
    decision = job.checkpoint.get("risk_decision")
    if decision:
        prior = db.get(AuthoringRun, decision["source"])
        risk = records.trial_risk(draft, prior, checked)
        if (
            not risk
            or prior.creator != job.creator
            or decision
            != dict(
                source=prior.id,
                proof=checked.evidence_hash,
                hash=risk["hash"],
                examiner=job.creator,
                at=job.checkpoint["confirmed_at"],
            )
        ):
            raise RunError("STALE_APPROVAL")
    if (
        not checked
        or not checked.package
        or (not decision and draft.status != "review")
        or job.checkpoint.get("proof_hash") != checked.evidence_hash
        or not (job.checkpoint.get("confirmed_at") or job.checkpoint.get("trial_only"))
        or checked.evidence_hash != digest(checked.evidence)
        or checked.evidence.get("draft") != draft.digest
        or checked.evidence["public"]["review"]["verdict"] != "通过"
        or db.get(AuthoringItem, (draft.task_id, draft.item_key)) is not None
    ):
        raise RunError("STALE_APPROVAL")
    return checked


def reconstruct(lease, material, raw, evidence):
    public = evidence["public"]
    manifest, fingerprint = read_package(raw)
    if (
        manifest.task_id != lease.task
        or manifest.item_key != lease.item
        or evidence["draft"] != lease.digest
        or public["checksum"] != compiler.sha(raw)
        or public["fingerprint"] != fingerprint
        or public["question_version_id"] != question_version_id(fingerprint)
        or public["revision"] != lease.revision
        or evidence["decision"] != digest(material.data["decision"])
        or evidence["preliminary"] != digest(material.data["preliminary"])
    ):
        raise RunError("STALE_APPROVAL")
    doc, files = validation.workspace(material)
    # A valid seal can predate a new deterministic check. Check the approved
    # snapshot with its own observations before any trial or paid evaluation.
    document = doc.model_dump(mode="json")
    observed = (evidence.get("behavior") or {}).get("transitions", {})
    conflicts = prompts.verified_conflicts(material.data, document, files, observed)
    errors = [*conflicts.values(), *prompts.reading_conflicts(document).values()]
    if errors:
        raise Rejected(
            "MATERIALS",
            "当前材料未通过最新检查，请修订并重新验证后再确认入库。\n"
            + "\n".join(errors)[:1500],
        )
    contrast = gate.verify(material, doc, evidence)
    candidate = validation.compile_version(doc, material, files, public["image"])
    with ZipFile(BytesIO(raw)) as z:
        packaged = json.loads(z.read("materials/vibeeval-release.json"))
    # Restore only a known earlier contract from the approved immutable package.
    # A fresh validation is required to switch graders. Never mix sealed trials.
    if doc.kind == "repository_understanding" and packaged.get(
        "worker"
    ) == compiler.worker_contract(False):
        candidate.release["worker"] = compiler.worker_contract(False)
    if (
        digest(candidate.release) != public["release_hash"]
        or digest(packaged) != public["release_hash"]
    ):
        raise RunError("CHECKPOINT_MISMATCH")
    return manifest, fingerprint, candidate, files, contrast


def release(lease, cfg, material):
    if not records.releases_enabled(material.data["kind"]):
        raise RunError("RELEASE_DISABLED")
    lease.step("approval")
    with lease.transaction() as (db, job, draft):
        reviewed = approval(db, draft, job)
        decision = job.checkpoint.get("risk_decision")
        preview = job.checkpoint.get("trial_only", False)
        previous_trial = (
            records.completed_trial(db, draft, reviewed) if not decision else None
        )
        cached = None
        if previous_trial:
            if preview or previous_trial.creator != job.creator:
                raise RunError("STALE_APPROVAL")
            cached = previous_trial.checkpoint["trial_result"]
            if certificate.score_warning(cached["receipt"]) and (
                job.checkpoint.get("trial_preview_hash")
                != previous_trial.checkpoint["preview_hash"]
            ):
                raise RunError("STALE_APPROVAL")
        elif job.checkpoint.get("trial_preview_hash"):
            raise RunError("STALE_APPROVAL")
        if decision:
            previous = db.get(AuthoringRun, decision["source"])
            trials = previous.checkpoint["trials"]
            trial_at = previous.updated_at
        evidence = reviewed.evidence
        evidence_hash = reviewed.evidence_hash
        raw = reviewed.package
        retained = []
        if preview and not cached:
            interrupted = db.scalar(
                records.recent_work(lease.task, lease.item)
                .where(
                    AuthoringRun.action == "release",
                    AuthoringRun.creator == job.creator,
                    AuthoringRun.revision == draft.revision,
                    AuthoringRun.digest == draft.digest,
                    AuthoringRun.status == "failed",
                    AuthoringRun.error_code == "TRIAL_FAILED",
                )
                .limit(1)
            )
            if (
                interrupted
                and interrupted.checkpoint.get("trial_only")
                and interrupted.checkpoint.get("proof_hash") == evidence_hash
            ):
                retained = interrupted.checkpoint.get("trials") or []
    manifest, fingerprint, candidate, files, contrast = reconstruct(
        lease, material, raw, evidence
    )
    if cfg.sandbox.images.get(candidate.spec.image_ref).id != candidate.spec.image_ref:
        raise RunError("IMAGE_MISMATCH")
    # A lost attempt must never silently resubmit a candidate or repeat billing.
    result = cached or material.checkpoint.get("trial_result")
    if cached:
        lease.step("trial_review")
        trial.verify_locked(
            lease,
            candidate,
            evidence["public"]["question_version_id"],
            contrast,
            cached["receipt"]["trials"],
            cached["seal"],
        )
    if decision:
        lease.step("trial_review")
        result = trial.accept_dispute(
            lease,
            candidate,
            evidence["public"]["question_version_id"],
            contrast,
            decision,
            trials,
            trial_at,
        )
    if result is None:
        if material.checkpoint.get("trial_started"):
            raise RunError("INTERRUPTED")
        lease.step("admission")
        lease.save(trial_started=True)
        seal, receipt = trial.run(
            lease,
            candidate,
            manifest,
            fingerprint,
            files,
            material.data["variants"].get("reference", {}),
            contrast,
            **({"retained": retained} if retained else {}),
        )
        result = dict(seal=seal, receipt=receipt, proof=evidence_hash)
        lease.save(trial_result=result)
    if (
        result["proof"] != evidence_hash
        or result["receipt"]["release_hash"] != evidence["public"]["release_hash"]
        or result["receipt"].get("protocol") != certificate.protocol(contrast)
        or (
            contrast
            and result["receipt"].get("contrast") != certificate.target(contrast)
        )
    ):
        raise RunError("CHECKPOINT_MISMATCH")
    # Prior consent cannot cover a newly observed inversion. Preserve the
    # original request and seal, then require a preview-bound decision.
    requires_decision = bool(
        not cached and not decision and certificate.score_warning(result["receipt"])
    )
    if preview or requires_decision:
        with lease.transaction() as (db, job, draft):
            if (
                bool(job.checkpoint.get("trial_only")) != preview
                or bool(job.checkpoint.get("confirmed_at")) == preview
                or approval(db, draft, job).evidence_hash != evidence_hash
                or job.checkpoint.get("trial_result") != result
            ):
                raise RunError("STALE_APPROVAL")
            job.checkpoint = {**job.checkpoint, "preview_hash": digest(result)}
            if requires_decision:
                job.checkpoint = {**job.checkpoint, "confirm_after_trial": True}
            lease.complete(db, job)
        return
    lease.step("publication")
    try:
        promote(lease, cfg, candidate, manifest, fingerprint, evidence_hash, result)
    except PaperBindingError as exc:
        raise Rejected(
            "ARCHIVE", "候选版本与归档不符或运行环境不可用，请检查 " + exc.field
        ) from None


def promote(lease, cfg, candidate, manifest, fingerprint, evidence_hash, result):
    # The only external check under the transaction is local Docker image
    # identity and runsc availability, shared with the ordinary binding path.
    sandbox = StageSandboxAdapter(cfg.sandbox, os.environ["SANDBOX_BACKEND_REF"])
    resources = SimpleNamespace(sandbox=sandbox)
    app = SimpleNamespace(state=SimpleNamespace(stage_resources=resources))
    with lease.transaction() as (db, job, draft):
        if not records.releases_enabled(draft.kind):
            raise RunError("RELEASE_DISABLED")
        checked = approval(db, draft, job)
        public = checked.evidence["public"]
        receipt = result["receipt"]
        if (
            checked.evidence_hash != evidence_hash
            or not job.checkpoint.get("confirmed_at")
            or job.checkpoint.get("trial_only")
            or receipt.get("protocol")
            != certificate.protocol((public.get("verification") or {}))
            or receipt.get("risk_decision") != job.checkpoint.get("risk_decision")
            or compiler.sha(checked.package) != public["checksum"]
            or manifest.task_id != draft.task_id
            or manifest.item_key != draft.item_key
            or receipt["release_hash"] != public["release_hash"]
            or public["fingerprint"] != fingerprint
            or digest(candidate.release) != public["release_hash"]
        ):
            raise RunError("STALE_APPROVAL")
        item = authoring.store_item(
            db, manifest, fingerprint, checked.package, public["checksum"]
        )
        stage = candidate.bind_checked(db, app, manifest, fingerprint)
        version = stage.question_version_id
        archive = db.get(PaperVersionBinding, version)
        seal = certificate.binding_hash(archive)
        if (
            version != public["question_version_id"]
            or seal != result["seal"]
            or not certificate.compatible(archive, receipt)
        ):
            raise RunError("TRIAL_MISMATCH")
        now = int(time.time())
        record = dict(
            public={
                **public,
                "trials": receipt["trials"],
                "trial_contrast": receipt.get("contrast"),
                "risk_accepted": bool(receipt.get("risk_decision")),
                "published_at": now,
            },
            validation_hash=evidence_hash,
            binding_hash=seal,
            receipt=receipt,
            checksum=public["checksum"],
            approved_by=lease.owner,
            approved_at=job.checkpoint["confirmed_at"],
            draft=lease.digest,
        )
        validation.proof(db, lease, "publication", record)
        db.add(
            AuthoringRelease(
                task_id=lease.task,
                item_key=lease.item,
                question_version_id=version,
                job_id=lease.id,
                checksum=public["checksum"],
                binding_hash=seal,
                receipt=receipt,
                created_at=now,
            )
        )
        draft.status = "published"
        draft.updated_at = now
        lease.complete(db, job)
        if not certificate.certified(db, resources, archive):
            raise RunError("TRIAL_MISMATCH")
        authoring.bound_item(item)
        if not authoring.item_summaries(db, [item], resources)[0]["selectable"]:
            raise RunError("TRIAL_MISMATCH")
