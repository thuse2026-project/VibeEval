"""Pin the grading inputs once for each sealed four-stage submission."""

import hashlib
import time
from collections import Counter

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert

from app.db.models import StageGradingJob
from app.exam_flow.types import EvidenceCutoff, FlowError, digest
from app.stage_resources.evidence import page


def evidence_basis(db, content, event_ids=None):
    artifact = content["artifact"]
    cutoff = EvidenceCutoff.model_validate(artifact["evidence"])
    if not any(
        phase["id"] == cutoff.coding_phase_id and phase["definition"]["key"] == "coding"
        for phase in content["phases"]
    ):
        raise ValueError("evidence cutoff belongs to a different coding phase")
    counts = Counter()
    fingerprint = hashlib.sha256()
    after = 0
    while True:
        items, after = page(db, cutoff, after=after, limit=100)
        for item in items:
            if event_ids is not None:
                event_ids.add(item["id"])
            counts[item["kind"]] += 1
            fingerprint.update(bytes.fromhex(digest(item)))
        if after is None:
            break
    return {
        **cutoff.model_dump(),
        "event_counts": dict(counts),
        "events_sha256": fingerprint.hexdigest(),
    }


def view(row):
    return {
        "submission_id": row.submission_id,
        "created_at": row.created_at,
        "basis": row.basis,
        "components": row.components,
    }


def create_job(metadata, exported, resources, *, event_ids=None):
    receipt, content = exported["receipt"], exported["content"]
    if metadata.get("definition", content["definition"]) != content["definition"]:
        raise HTTPException(409, "封存答卷与本场试卷不一致")
    binding = {}
    if content["definition"] == "r2-custom-paper":
        for field in (
            "question_version_id",
            "grading_ref",
            "definition_version",
            "task_version",
        ):
            if not metadata.get(field) or metadata[field] != content.get(field):
                raise HTTPException(409, "封存答卷与本场题目版本或评分依据不一致")
        binding = {
            field: content[field] for field in ("question_version_id", "grading_ref")
        }
    elif content["definition"] != "r2-four-stage":
        raise HTTPException(409, "该考试未配置按题评分任务")
    if (
        receipt["id"] != metadata["submission_id"]
        or content["stage_id"] != metadata["stage_id"]
        or digest(content) != receipt["content_sha256"]
    ):
        raise HTTPException(409, "答卷内容与封存回执不一致")
    basis = {
        **binding,
        "definition_version": content["definition_version"],
        "task_version": content["task_version"],
        "stage_id": content["stage_id"],
        "content_sha256": receipt["content_sha256"],
        "answers": [
            {
                "phase_id": p["id"],
                "question_id": q["id"],
                "revision": p["answers"].get(q["id"], {}).get("revision"),
            }
            for p in content["phases"]
            if "edit_answers" in p["definition"]["capabilities"]
            for q in (p["questions"] or [])
        ],
    }
    components = {"answers": {"status": "pending", "score": None}}
    with resources.factory.begin() as db:
        if receipt["kind"] == "code":
            try:
                basis["code_sha256"] = content["artifact"]["sha256"]
                evidence = evidence_basis(db, content, event_ids)
            except (KeyError, TypeError, ValueError, FlowError) as error:
                raise HTTPException(503, "封存证据暂不可读，请恢复后重试") from error
            basis["evidence"] = evidence
            components["objective"] = {"status": "pending", "score": None}
            components["process"] = {
                "status": (
                    "needs_review"
                    if evidence["completeness"] == "partial"
                    else "pending"
                ),
                "reason": evidence["reason"],
                "score": None,
            }
        sid = receipt["id"]
        db.execute(
            insert(StageGradingJob)
            .values(
                submission_id=sid,
                created_at=int(time.time()),
                basis=basis,
                components=components,
            )
            .on_conflict_do_nothing(index_elements=["submission_id"])
        )
        rule_hash = metadata.get("marking_rule_hash")
        row = db.get(StageGradingJob, sid, with_for_update=bool(rule_hash))
        if row.basis != basis:
            raise HTTPException(409, "已建任务的评分依据与本次读取不一致")
        if rule_hash:
            previous_hash = row.components.get("marking_rule_hash")
            if previous_hash is None:
                row.components = {**row.components, "marking_rule_hash": rule_hash}
            elif previous_hash != rule_hash:
                raise HTTPException(409, "当前评分材料与本题已绑定的版本不一致")
        return view(row)
