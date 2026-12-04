"""Expose authenticated imported questions to the R2 paper builder."""

from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from app.admin import authoring
from app.admin.authoring_package import VERSION_PREFIX, question_version_id
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.models import AuthoringItem, AuthoringTask

router = APIRouter(
    prefix="/api/v1/admin/r2/questions",
    dependencies=[Depends(current_session), Depends(require_browser_header)],
)


def _owned_imports(examiner):
    return (
        select(AuthoringItem)
        .join(AuthoringTask)
        .where(AuthoringTask.creator == examiner, AuthoringItem.status == "imported")
    )


class ImportedQuestionBank:
    def __init__(self, base, approved_stages, paper_rules):
        self.base = base
        self.approved_stages = dict(approved_stages or {})
        self.paper_rules = paper_rules
        self.resources = None

    def stage_for(self, item):
        stage = self.approved_stages.get(item.content_sha256)
        version = question_version_id(item.content_sha256)
        if (
            stage is None
            or not version
            or stage.kind != item.kind
            or stage.source_commit != item.source_version
        ):
            return None
        rule = self.paper_rules.get((version, stage.grading_ref))
        if getattr(rule, "fingerprint", None) != stage.grading_ref:
            return None
        specs = getattr(self.resources, "specs", {})
        resource = specs.get(stage.resource_ref)
        if resource is None or resource.task_version != stage.task_version:
            return None
        return stage.model_copy(update={"question_version_id": version})

    def resolve_versions(self, db, examiner, versions):
        ordinary = [
            version for version in versions if not version.startswith(VERSION_PREFIX)
        ]
        result = (
            self.base.resolve_versions(db, examiner, ordinary)
            if ordinary and self.base
            else {}
        )
        hashes = [
            version[len(VERSION_PREFIX) :]
            for version in versions
            if version.startswith(VERSION_PREFIX)
        ]
        if hashes:
            rows = db.scalars(
                _owned_imports(examiner).where(AuthoringItem.content_sha256.in_(hashes))
            )
            result.update(
                {
                    question_version_id(item.content_sha256): self.stage_for(item)
                    for item in rows
                }
            )
        return result

    def list_versions(self, db, examiner, scope, status):
        list_base = getattr(self.base, "list_versions", None)
        items = list(list_base(db, examiner, scope)) if list_base else []
        if status:
            items = [item for item in items if item["import_status"] == status]
        if scope != "mine":
            return items
        known = {item["question_version_id"] for item in items}
        for item in db.scalars(
            _owned_imports(examiner).order_by(AuthoringItem.updated_at.desc())
        ):
            version = question_version_id(item.content_sha256)
            stage = self.stage_for(item)
            item_status = "ready" if stage else "validating"
            if not version or version in known or (status and status != item_status):
                continue
            known.add(version)
            items.append(
                {
                    "question_id": item.item_key,
                    "question_version_id": version,
                    "title": item.title,
                    "kind": item.kind,
                    "repository_id": stage.repository_id if stage else item.repository,
                    "repository_name": item.repository,
                    "source_commit": item.source_version,
                    "import_status": item_status,
                    "scope": "mine",
                }
            )
        return items


@router.get("")
def questions(
    scope: Literal["public", "mine"],
    request: Request,
    import_status: Literal["ready", "validating", "failed"] | None = None,
    examiner=Depends(current_session),
):
    with authoring.factory(request)() as db:
        items = request.app.state.imported_question_bank.list_versions(
            db, examiner.username, scope, import_status
        )
        return authoring.response({"items": items})
