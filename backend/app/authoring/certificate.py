"""Link an immutable binding to the exact seal exercised in an isolated exam."""

from dataclasses import dataclass

from sqlalchemy import select

from app.db.models import AuthoringProof, AuthoringRelease, AuthoringRun
from app.exam_flow.types import digest

ADMISSION = "evidence-trial-1"
TEXT_SAMPLES = ("reference", "partial", "blank", "equivalent", "mistake")


def distinguished(trials, contrast):
    """A whole-paper score difference cannot substitute for the selected criterion."""
    try:
        if (
            not contrast["digest"]
            or tuple(t["sample"] for t in trials) != TEXT_SAMPLES
            or len({t["answers_hash"] for t in trials}) != len(TEXT_SAMPLES)
        ):
            return False
        target = contrast["criterion"]
        maximum = contrast["maximum"]
        ref, part, empty, positive, negative = trials
        scores = [t["scores"][target] for t in trials]
        return (
            all(type(s) in (float, int) and 0 <= s <= maximum for s in scores)
            and 80 <= ref["total"] <= 100
            and 80 <= positive["total"] <= 100
            and ref["total"] > part["total"] > empty["total"] == 0
            and scores[0] == scores[3] == maximum > scores[4]
            and scores[2] == 0
        )
    except (KeyError, ValueError, TypeError, IndexError):
        return False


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
        receipt.get("worker") != worker_contract(coding)
        or receipt.get("version") != archive.question_version_id
        or not isinstance(trials, list)
    ):
        return False
    expected = ["reference"] if coding else ["reference", "partial", "blank"]
    # Historical, already published releases retain their signed trial set.
    # New approvals require ADMISSION at promotion, never implicitly downgrade.
    if "protocol" in receipt:
        if receipt["protocol"] != ADMISSION:
            return False
        if not coding:
            expected = list(TEXT_SAMPLES)
            if not distinguished(trials, receipt.get("contrast")):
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
        select(AuthoringRelease, AuthoringProof)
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
    for publication, proof in rows:
        if (
            digest(proof.evidence) == proof.evidence_hash
            and proof.evidence.get("binding_hash") == seal
            and proof.evidence.get("checksum") == publication.checksum
            and proof.evidence.get("receipt") == publication.receipt
            and compatible(archive, publication.receipt)
        ):
            return True
    return False
