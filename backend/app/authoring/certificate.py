"""Link an immutable binding to the exact seal exercised in an isolated exam."""

from dataclasses import dataclass

from sqlalchemy import select

from app.db.models import AuthoringProof, AuthoringRelease, AuthoringRun
from app.exam_flow.types import digest

ADMISSION = "evidence-trial-1"
PAIR = "evidence-pair-2"
PAIR_SAMPLES = ("reference", "mistake")
TEXT_SAMPLES = ("reference", "partial", "blank", "equivalent", "mistake")


def protocol(contrast):
    return (
        PAIR
        if isinstance(contrast, dict) and contrast.get("profile") == "standard"
        else ADMISSION
    )


def target(contrast):
    check = dict(
        criterion=contrast["criterion"],
        maximum=contrast["maximum"],
        digest=digest(contrast),
    )
    if protocol(contrast) == PAIR:
        check["profile"] = "standard"
    return check


def target_scores_differ(scores, maximum):
    """Explain the selected point independently of any grader review flags."""
    return scores["reference"] == maximum > scores["mistake"] and (
        "equivalent" not in scores or scores["equivalent"] == maximum
    )


def contrast_outcome(trials, contrast):
    """Only a disagreement on a complete, otherwise valid trial can be acknowledged."""
    try:
        pair = protocol(contrast) == PAIR
        expected = PAIR_SAMPLES if pair else TEXT_SAMPLES
        if (
            not contrast["digest"]
            or tuple(t["sample"] for t in trials) != expected
            or len({t["answers_hash"] for t in trials if t["answers_hash"]})
            != len(expected)
        ):
            return None
        target = contrast["criterion"]
        maximum = contrast["maximum"]
        ref = trials[0]
        scores = [t["scores"][target] for t in trials]
        if not (
            type(maximum) in (float, int)
            and 0 < maximum <= 100
            and all(type(s) in (float, int) and 0 <= s <= maximum for s in scores)
            and all(
                type(t["total"]) in (float, int) and 0 <= t["total"] <= 100
                for t in trials
            )
            and 80 <= ref["total"] <= 100
        ):
            return None
        if not pair:
            _, part, empty, positive, _ = trials
            if not (
                80 <= positive["total"] <= 100
                and ref["total"] > part["total"] > empty["total"] == 0
                and scores[2] == 0
            ):
                return None
        if any(t.get("review_note") for t in trials):
            return "disputed"
        by_sample = dict(zip(expected, scores, strict=True))
        return "distinct" if target_scores_differ(by_sample, maximum) else "disputed"
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        return None


def distinguished(trials, contrast):
    return contrast_outcome(trials, contrast) == "distinct"


def score_warning(receipt):
    """Report aggregate variance separately from target discrimination."""
    if receipt.get("protocol") != PAIR:
        return None
    trials, target = receipt.get("trials"), receipt.get("contrast")
    if not distinguished(trials, target):
        return None
    ref, other = trials
    if ref["total"] > other["total"]:
        return None
    criterion = target["criterion"]
    others = sum(
        v != other["scores"].get(k) for k, v in ref["scores"].items() if k != criterion
    )
    return (
        f"评分波动 · 目标评分点 {criterion} 的参考答案得 {ref['scores'][criterion]:g} 分，"
        f"易错答案得 {other['scores'][criterion]:g} 分。另有 {others} 个评分点得分不同，"
        "易错卷总分不低于参考卷。请核对评分明细，决定是否入库。"
    )


def risk_hash(source, proof, trials, contrast):
    return digest(["trial-risk-v1", source, proof, trials, contrast])


def accepted_risk(receipt):
    decision = receipt.get("risk_decision")
    if not isinstance(decision, dict):
        return False
    return all(
        decision.get(k) for k in ("source", "proof", "examiner", "at")
    ) and decision.get("hash") == risk_hash(
        decision["source"], decision["proof"], receipt["trials"], receipt["contrast"]
    )


def binding_hash(row):
    return digest(
        dict(
            version=row.question_version_id,
            source=row.input_sha256,
            stage=row.stage,
            resource=row.spec,
            questions=row.questions,
            marking=row.marking,
            objective=row.objective,
        )
    )


@dataclass(frozen=True)
class TrialPermit:
    version: str
    seal: str


def compatible(archive, receipt):
    from app.authoring.compiler import worker_contract

    if not isinstance(receipt, dict):
        return False
    coding = archive.stage.get("submission_kind") == "code"
    trials = receipt.get("trials")
    if (
        receipt.get("worker")
        not in (worker_contract(coding), worker_contract(coding, indexed=True))
        or receipt.get("version") != archive.question_version_id
        or not isinstance(trials, list)
    ):
        return False
    expected = ["reference"] if coding else ["reference", "partial", "blank"]
    # Historical, already published releases retain their signed trial set.
    # New approvals require ADMISSION at promotion, never implicitly downgrade.
    if "protocol" in receipt:
        if receipt["protocol"] != (
            ADMISSION if coding else protocol(receipt.get("contrast"))
        ):
            return False
        if not coding:
            expected = list(
                PAIR_SAMPLES if receipt["protocol"] == PAIR else TEXT_SAMPLES
            )
            outcome = contrast_outcome(trials, receipt.get("contrast"))
            if outcome is None or (
                outcome == "disputed" and not accepted_risk(receipt)
            ):
                return False
            if outcome == "distinct" and "risk_decision" in receipt:
                return False
    if "risk_decision" in receipt and (coding or "protocol" not in receipt):
        return False
    return (
        [t.get("sample") for t in trials if isinstance(t, dict)] == expected
        and len(trials) == len(expected)
        and all(
            t.get("locked") is True
            and t.get("receipt")
            and t.get("worker_completed")
            and t.get("rule")
            == archive.stage["grading_ref"].removeprefix("paper-rule:")
            for t in trials
        )
    )


def certified(db, resources, archive):
    if not str(archive.stage.get("task_version", "")).startswith("auth-"):
        return True
    seal = binding_hash(archive)
    # Only the in-process isolated trial injects a permit. Neither browser,
    # candidate archive nor uploaded package may supply one.
    if getattr(resources, "authoring_trial", None) == TrialPermit(
        archive.question_version_id, seal
    ):
        return True
    rows = db.execute(
        select(AuthoringRelease, AuthoringProof, AuthoringRun)
        .join(AuthoringProof, AuthoringProof.job_id == AuthoringRelease.job_id)
        .join(AuthoringRun, AuthoringRun.id == AuthoringRelease.job_id)
        .where(
            AuthoringRelease.question_version_id == archive.question_version_id,
            AuthoringRelease.binding_hash == seal,
            AuthoringProof.role == "publication",
            AuthoringRun.status == "done",
            AuthoringRun.action == "release",
            AuthoringProof.digest == AuthoringRun.digest,
            AuthoringRun.revision == AuthoringProof.revision,
            AuthoringRelease.task_id == AuthoringRun.task_id,
            AuthoringRelease.item_key == AuthoringRun.item_key,
        )
    )
    for publication, proof, job in rows:
        decision = publication.receipt.get("risk_decision")
        if decision is not None and (
            not isinstance(decision, dict)
            or decision != job.checkpoint.get("risk_decision")
            or decision.get("proof") != proof.evidence.get("validation_hash")
            or decision.get("examiner") != job.creator
            or decision.get("examiner") != proof.evidence.get("approved_by")
            or decision.get("at") != proof.evidence.get("approved_at")
        ):
            continue
        if (
            digest(proof.evidence) == proof.evidence_hash
            and proof.evidence.get("binding_hash") == seal
            and proof.evidence.get("checksum") == publication.checksum
            and proof.evidence.get("receipt") == publication.receipt
            and compatible(archive, publication.receipt)
        ):
            return True
    return False
