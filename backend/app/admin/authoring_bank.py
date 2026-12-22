"""Expose the public catalogue and each examiner’s private imports."""

from typing import Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from app.admin import authoring
from app.admin.authoring_package import VERSION_PREFIX, question_version_id
from app.admin.paper_binding import resolve_bound_versions
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.models import AuthoringItem, AuthoringTask
from app.exam_flow.types import digest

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


def _stages(db, items):
    ready = {
        question_version_id(item.content_sha256)
        for item in items
        if item.content_sha256 and item.binding_status == "ready"
    }
    return resolve_bound_versions(db, ready) if ready else {}


class FixedPaperCatalogue:
    """Advertise existing fixed-paper questions while their custom bindings are pending."""

    def __init__(self, stages, specs, sources):
        self.items = []
        for stage in stages:
            source = sources.get(stage.key)
            if source is None:
                continue
            kind, repository, revision = source
            spec = specs[stage.resource_ref]
            version = digest(
                [stage.model_dump(mode="json"), spec.model_dump(mode="json")]
            )
            self.items.append(
                {
                    "question_id": stage.key,
                    "question_version_id": f"fixed-{version}",
                    "title": stage.title,
                    "kind": kind,
                    "scope": "public",
                    "repository_id": repository.lower(),
                    "repository_name": repository,
                    "source_commit": revision or stage.task_version,
                    "import_status": "validating",
                }
            )
        self.versions = {item["question_version_id"] for item in self.items}

    def list_versions(self, _db, _examiner, scope):
        return self.items if scope == "public" else []

    def resolve_versions(self, _db, _examiner, versions):
        return {version: None for version in versions if version in self.versions}


class ImportedQuestionBank:
    def __init__(self, base):
        self.base = base

    def resolve_versions(self, db, examiner, versions):
        ordinary = [
            version for version in versions if not version.startswith(VERSION_PREFIX)
        ]
        result = (
            dict(self.base.resolve_versions(db, examiner, ordinary))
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
            ).all()
            stages = _stages(db, rows)
            for item in rows:
                version = question_version_id(item.content_sha256)
                result[version] = stages.get(version)
        return result

    def list_versions(self, db, examiner, scope, status):
        list_base = getattr(self.base, "list_versions", None)
        items = list(list_base(db, examiner, scope)) if list_base else []
        if status:
            items = [item for item in items if item["import_status"] == status]
        if scope != "mine":
            return items
        known = {item["question_version_id"] for item in items}
        rows = db.scalars(
            _owned_imports(examiner).order_by(AuthoringItem.updated_at.desc())
        ).all()
        stages = _stages(db, rows)
        for item in rows:
            version = question_version_id(item.content_sha256)
            stage = stages.get(version)
            item_status = (
                "ready"
                if stage
                else "failed" if item.binding_status == "failed" else "validating"
            )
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
                    "source_commit": (
                        stage.source_commit if stage else item.source_version
                    ),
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
