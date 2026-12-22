"""Read-only replay of single-item phase0_live_trial receipts.

Supply independently recorded content digests, not IDs chosen by a model.
This only verifies recorded relationships. It does not attest to the environment
or authorize a release. No model client or sandbox is started.
"""

import argparse
import hashlib
import json
import os
import re
from io import BytesIO
from zipfile import ZipFile

from phase0_release import canonical
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.admin.authoring_package import question_version_id, read_package
from app.admin.four_stage import score_inputs
from app.admin.paper_binding import existing_binding
from app.db.config import get_database_url
from app.db.models import (
    AuthoringItem,
    AuthoringTask,
    ExamFlowAttempt,
    ExamGradePublication,
    ExaminerRoom,
    ExamSession,
    PaperVersionBinding,
    StageGradingJob,
    StageWorkspace,
)
from app.exam_flow.types import digest
from app.grading.four_worker import AnswerSuggestion, validate_text
from app.grading.paper_rules import PaperRule


def replay(db, receipt):
    job = db.scalars(
        select(StageGradingJob).where(
            StageGradingJob.basis["content_sha256"].astext == receipt
        )
    ).one()
    version = job.basis["question_version_id"]
    row = db.get(PaperVersionBinding, version)
    workspace = db.scalars(
        select(StageWorkspace).filter_by(stage_id=job.basis["stage_id"])
    ).one()
    attempt = db.scalars(
        select(ExamFlowAttempt).filter_by(attempt_id=workspace.attempt_id)
    ).one()
    session = db.get(ExamSession, workspace.session_id)
    assert attempt.session_id == session.session_id
    room = db.scalars(
        select(ExaminerRoom).filter_by(invitation_hash=session.invitation_hash)
    ).one()
    item = db.scalars(
        select(AuthoringItem)
        .join(AuthoringTask)
        .where(
            AuthoringTask.creator == room.creator,
            AuthoringItem.content_sha256 == row.input_sha256,
            AuthoringItem.binding_status == "ready",
        )
    ).one()
    assert hashlib.sha256(item.package).hexdigest() == item.package_sha256
    meta, sha = read_package(item.package)
    assert question_version_id(sha) == version
    definition = existing_binding(db, version, sha)
    assert definition.kind == meta.kind and definition.title == meta.title
    assert definition.repository_id == meta.repository
    assert definition.source_commit == meta.source_version
    with ZipFile(BytesIO(item.package)) as package:
        raw = package.read("materials/vibeeval-release.json")
        release = json.loads(raw)
        assert raw == canonical(release) and release["format"] == "phase0-text-1"
        assert (
            release["document_sha256"]
            == hashlib.sha256(package.read("QUESTION.md")).hexdigest()
        )
    assert release["resource"] == row.spec == workspace.spec_json
    assert not row.objective and workspace.read_only and workspace.status == "sealed"
    assert workspace.sandbox_image_ref == row.spec["image_ref"]
    assert definition.resource_ref == "paper-resource:" + digest(row.spec)
    assert release["marking"] == row.marking
    rule = PaperRule.model_validate(row.marking)
    assert definition.grading_ref == "paper-rule:" + rule.fingerprint
    assert release["kind"] == definition.kind
    # The stage template supplies the profile name. save_binding uses the
    # package title and paper assembly replaces the stage key with item-1.
    profile = {**release["stage"], "title": meta.title}
    assert profile == {k: row.stage[k] for k in profile}
    assert row.questions == {
        digest(items): items for items in release["questions"].values()
    }

    (stage,) = attempt.state_json["stages"]
    assert stage["definition"] == {**row.stage, "key": "item-1"}
    assert stage["receipt"]["id"] == job.submission_id
    content = stage["submission"]
    assert digest(content) == receipt == stage["receipt"]["content_sha256"]
    assert content["stage_id"] == workspace.stage_id
    assert content["question_version_id"] == version
    assert content["grading_ref"] == definition.grading_ref
    for phase, actual, bound in zip(
        release["phases"], content["phases"], row.stage["phases"], strict=True
    ):
        questions = release["questions"][phase["key"]]
        assert phase == {k: v for k, v in bound.items() if k != "question_ref"}
        assert actual["definition"] == bound
        assert digest(questions) == bound["question_ref"]
        assert actual["questions"] == questions

    questions, answers, criteria, interview = rule.material(content, False)
    assert interview is None
    outcome = job.components["answers"]
    assert (
        outcome["status"] == "suggested" and outcome["attempts"][-1]["failure"] is None
    )
    contract = outcome["worker_binding"]
    assert contract["basis"] == digest(job.basis)
    schema = AnswerSuggestion.model_json_schema()
    assert release["worker"] == {
        "prompt": contract["prompt_version"],
        "system_sha256": contract["system_hash"],
        "schema_sha256": digest(schema),
    }
    assert contract["input_hash"] == digest(
        dict(
            questions=questions,
            answers=answers,
            criteria=criteria,
            output_schema=schema,
        )
    )
    proposal = validate_text(json.dumps(outcome["suggestion"]), criteria, answers)
    review = job.components["examiner_review"]
    assert review["basis"] == contract["basis"] and review["rubric"] == digest(criteria)
    assert review["components_hash"] == score_inputs(job)
    assert (
        review["marking_rule_hash"]
        == job.components["marking_rule_hash"]
        == rule.fingerprint
    )
    # The documented lab runs always adopted the checked suggestion unchanged.
    assert review["scores"] == {m["key"]: m["score"] for m in proposal["marks"]}
    total = round(sum(review["scores"].values()), 2)
    pub = db.get(ExamGradePublication, session.session_id).record
    (result,) = pub["stages"]
    assert result["submission_id"] == job.submission_id
    assert result["review_hash"] == digest(review)
    assert total == review["final"] == result["score"] == pub["total"]
    return dict(receipt=receipt, version=version, marking=rule.fingerprint, total=total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", nargs="+")
    args = parser.parse_args()
    url = get_database_url()
    if (
        not __debug__
        or os.getenv("VIBEEVAL_TEST_EXAMINER_ROOMS") != "1"
        or url.host != "127.0.0.1"
        or url.query
        or not all(re.fullmatch("[0-9a-f]{64}", x) for x in args.receipts)
        or len(set(args.receipts)) != len(args.receipts)
    ):
        raise ValueError("requires isolated local DB and distinct content digests")
    with Session(create_engine(url, hide_parameters=True)) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        results = [replay(db, receipt) for receipt in args.receipts]
        for result in results:
            print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
