"""Expose the public catalogue and each examiner’s private imports."""

import json
import os
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import select

from app.admin import authoring
from app.admin.authoring_package import VERSION_PREFIX, question_version_id
from app.admin.paper_binding import (
    DATASETTE_STAGES,
    PaperBindingError,
    bind_release,
    resolve_bound_versions,
)
from app.admin.papers import check_archived_resources
from app.admin.router import current_session
from app.core.security import require_browser_header
from app.db.models import AuthoringItem, AuthoringTask, PaperVersionBinding
from app.exam_flow.types import PublicQuestion, digest
from app.grading.four_rules import PROCESS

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


def _catalogue_rows(db, query):
    """Prefer an examiner's ready import, retaining the most recent position."""
    rows = db.scalars(
        query.order_by(
            AuthoringItem.updated_at.desc(),
            AuthoringItem.task_id,
            AuthoringItem.item_key,
        )
    )
    selected = {}
    for row in rows:
        key = row.content_sha256
        if not key:
            continue
        if key not in selected or (
            selected[key].binding_status != "ready" and row.binding_status == "ready"
        ):
            selected[key] = row
    return list(selected.values())


class FixedPaperCatalogue:
    """Expose only explicitly published or verified fixed-paper versions."""

    @classmethod
    def from_exam(cls, definition, specs):
        tinydb_commit = None
        if any(stage.key.startswith("tinydb-") for stage in definition.stages):
            tinydb_manifest = (
                Path(__file__).resolve().parents[3]
                / "maintainer/tinydb-pilot/package-manifest-v1.json"
            )
            tinydb_commit = json.loads(tinydb_manifest.read_text(encoding="utf-8"))[
                "source_commit"
            ]
        return cls(
            definition.stages,
            specs,
            {
                "tinydb-understanding": (
                    "repository_understanding",
                    "TinyDB",
                    tinydb_commit,
                ),
                "tinydb-review": ("code_review", "TinyDB", tinydb_commit),
                "column-statistics": ("feature_extension", "Datasette", None),
                "facet-pagination": ("bug_fix", "Datasette", None),
            },
        )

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
                    "import_status": "fixed_only",
                    "message": "可使用原固定卷。单题尚未归档。",
                }
            )
        self.public_versions = json.loads(
            os.getenv("VIBEEVAL_PUBLIC_PAPER_VERSIONS", "{}")
        )
        self.previews = {}
        directory = Path(__file__).parent
        booking = directory / "booking_catalogue.json"
        campus = directory / "campus_catalogue.json"
        previews = json.loads(booking.read_text(encoding="utf-8"))
        previews.extend(json.loads(campus.read_text(encoding="utf-8")))
        for preview in previews:
            item = {
                "question_id": preview["question_id"],
                "title": preview["title"],
                "kind": preview["kind"],
                "scope": "public",
                "repository_id": "vibeeval",
                "repository_name": "VibeEval",
                "source_commit": preview.get(
                    "source_commit", "47a3e35774194b149446c3cc4dbf649bf74928bd"
                ),
                "import_status": "validating",
            }
            version = "fixed-" + digest([item, preview])
            self.items.append({**item, "question_version_id": version})
            self.previews[version] = {
                "questions": preview["questions"],
                "phases": preview["phases"],
            }
        self.versions = {item["question_version_id"] for item in self.items}

    def bind_published_code(self, app):
        for item in self.items:
            key = item["question_id"]
            if key in self.public_versions or key not in DATASETTE_STAGES.values():
                continue
            try:
                with app.state.entry.factory.begin() as db:
                    stage = bind_release(db, app, item["kind"])
                self.public_versions[key] = stage.question_version_id
            except PaperBindingError as error:
                item["message"] = f"题目资源绑定未完成（{error.code} · {error.field}）"
                item["import_status"] = "failed" if error.failed else "validating"
            except (ValueError, KeyError, TypeError):
                item.update(
                    import_status="failed",
                    message="发布题面与评分规则不匹配，请核对版本。",
                )

    def _bound(self, db, keys):
        ids = {self.public_versions[key] for key in keys if key in self.public_versions}
        return resolve_bound_versions(db, ids) if ids else {}

    def list_versions(self, db, _examiner, scope):
        if scope != "public":
            return []
        bound = self._bound(db, (item["question_id"] for item in self.items))
        result = []
        for item in self.items:
            stage = bound.get(self.public_versions.get(item["question_id"]))
            if stage is not None and stage.key == item["question_id"]:
                item = {
                    **item,
                    "question_version_id": stage.question_version_id,
                    "repository_id": stage.repository_id,
                    "source_commit": stage.source_commit,
                    "title": stage.title,
                    "import_status": "ready",
                }
                item.pop("message", None)
            elif item["question_id"] in self.public_versions:
                item = {
                    **item,
                    "import_status": "failed",
                    "message": authoring.ARCHIVE_WARNING,
                }
            result.append(item)
        return result

    def resolve_versions(self, db, _examiner, versions):
        bound = self._bound(db, (item["question_id"] for item in self.items))
        result = {
            item["question_version_id"]: None
            for item in self.items
            if item["question_version_id"] in versions
        }
        for key, version in self.public_versions.items():
            stage = bound.get(version)
            if version in versions and stage is not None and stage.key == key:
                result[version] = stage
        return result


class ImportedQuestionBank:
    def __init__(self, base):
        self.base = base

    def resolve_versions(self, db, examiner, versions):
        ordinary = [version for version in versions]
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
            stages = authoring.bound_stages(db, rows)
            for item in rows:
                version = question_version_id(item.content_sha256)
                if version not in result:
                    result[version] = stages.get(version)
        return result

    def list_versions(self, db, examiner, scope, status, resources=None):
        list_base = getattr(self.base, "list_versions", None)
        items = list(list_base(db, examiner, scope)) if list_base else []
        if status:
            items = [item for item in items if item["import_status"] == status]
        if scope != "mine":
            return items
        known = {item["question_version_id"] for item in items}
        rows = _catalogue_rows(db, _owned_imports(examiner))
        stages = authoring.bound_stages(db, rows)
        issues = authoring.resource_issues(db, resources, stages) if resources else {}
        for item in rows:
            version = question_version_id(item.content_sha256)
            stage = stages.get(version)
            if not version or version in known:
                continue
            summary = _private_summary(item, stage)
            if issue := issues.get(version):
                summary.update(import_status=issue[0], message=issue[1])
            if not status or status == summary["import_status"]:
                known.add(version)
                items.append(summary)
        return items

    def visible_detail(self, db, examiner, key, version):
        # Do not treat knowledge of a private version hash as permission.
        if version.startswith(VERSION_PREFIX) and self.base:
            for item in self.base.list_versions(db, examiner, "public"):
                if (
                    item["question_id"] == key
                    and item["question_version_id"] == version
                ):
                    return (
                        item,
                        self.base.resolve_versions(db, examiner, [version])[version],
                    )
        if version.startswith(VERSION_PREFIX):
            matches = _catalogue_rows(
                db,
                _owned_imports(examiner).where(
                    AuthoringItem.item_key == key,
                    AuthoringItem.content_sha256 == version[len(VERSION_PREFIX) :],
                ),
            )
            if matches:
                row = matches[0]
                stage = authoring.bound_stages(db, matches).get(version)
                item = _private_summary(row, stage)
                if stage is None:
                    item["message"] = (
                        row.message
                        if row.binding_status != "ready"
                        else authoring.ARCHIVE_WARNING
                    )
                return item, stage
        elif list_base := getattr(self.base, "list_versions", None):
            for scope in ("public", "mine"):
                for item in list_base(db, examiner, scope):
                    if (
                        item.get("question_id") != key
                        or item.get("question_version_id") != version
                    ):
                        continue
                    visible = self.base.resolve_versions(db, examiner, [version])
                    if version in visible:
                        summary = {k: item[k] for k in SUMMARY_FIELDS if k in item}
                        if isinstance(self.base, FixedPaperCatalogue):
                            summary.update(self.base.previews.get(version, {}))
                        return summary, visible[version]
        raise HTTPException(404, "未找到可查看的题目版本")


SUMMARY_FIELDS = (
    "question_id",
    "question_version_id",
    "title",
    "kind",
    "scope",
    "repository_id",
    "repository_name",
    "source_commit",
    "import_status",
    "message",
)


def _private_summary(item, stage):
    if stage:
        status = "ready"
    elif item.binding_status in {"failed", "ready"}:
        status = "failed"
    else:
        status = "validating"
    return {
        "question_id": item.item_key,
        "question_version_id": question_version_id(item.content_sha256),
        "title": item.title,
        "kind": item.kind,
        "repository_id": stage.repository_id if stage else item.repository,
        "repository_name": item.repository,
        "source_commit": stage.source_commit if stage else item.source_version,
        "import_status": status,
        "scope": "mine",
        **(
            {
                "message": (
                    item.message
                    if item.binding_status != "ready"
                    else authoring.ARCHIVE_WARNING
                )
            }
            if not stage
            else {}
        ),
    }


@router.get("")
def questions(
    scope: Literal["public", "mine"],
    request: Request,
    import_status: Literal["ready", "fixed_only", "validating", "failed"] | None = None,
    examiner=Depends(current_session),
):
    bank = request.app.state.imported_question_bank
    if (
        scope == "public"
        and isinstance(bank.base, FixedPaperCatalogue)
        and os.getenv("VIBEEVAL_R2_RELEASE")
    ):
        bank.base.bind_published_code(request.app)
    with authoring.factory(request)() as db:
        items = bank.list_versions(db, examiner.username, scope, None)
        versions = [
            item["question_version_id"]
            for item in items
            if item["import_status"] == "ready"
        ]
        stages = (
            bank.resolve_versions(db, examiner.username, versions) if versions else {}
        )
        issues = authoring.resource_issues(
            db, request.app.state.stage_resources, {v: stages.get(v) for v in versions}
        )
        for item in items:
            if item["import_status"] != "ready":
                continue
            if issue := issues.get(item["question_version_id"]):
                item.update(import_status=issue[0], message=issue[1])
        if import_status:
            items = [item for item in items if item["import_status"] == import_status]
        return authoring.response({"items": items})


@router.get("/{question_id}/versions/{question_version_id}")
def question_detail(
    question_id: str,
    question_version_id: str,
    request: Request,
    examiner=Depends(current_session),
):
    """Preview only the visible version's opening prompt, never its grading bundle."""
    bank = request.app.state.imported_question_bank
    with authoring.factory(request)() as db:
        result, stage = bank.visible_detail(
            db, examiner.username, question_id, question_version_id
        )
        if result["import_status"] != "ready":
            return authoring.response(result)
        if not stage or stage.question_version_id != question_version_id:
            raise HTTPException(409, "题目版本已变更，请刷新题库后核对")
        result["phases"] = [
            {"title": phase.title, "duration_seconds": phase.duration_seconds}
            for phase in stage.phases
        ]
        if stage.resource_ref.startswith("paper-resource:"):
            try:
                check_archived_resources(
                    db, request.app.state.stage_resources, (stage,)
                )
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                raise HTTPException(
                    409, str(exc.detail).replace("第 1 题的", "本题的", 1)
                ) from exc
            binding = db.get(PaperVersionBinding, question_version_id)
            if binding is None or not isinstance(binding.questions, dict):
                raise HTTPException(409, "本题公开材料暂不可读")
            # Only public workspace paths and point totals belong in the preview.
            code = bool(binding.marking.get("objective_sha256"))
            answers = sum(c["maximum"] for c in binding.marking["criteria"])
            process = sum(points for _, points, _ in PROCESS) if code else 0
            result["resources"] = {
                "files": len(binding.spec["files"]),
                "writable": binding.spec.get("writable", []),
                "answers": answers,
                "process": process,
                "objective": 100 - answers - process if code else 0,
            }
            prompts = binding.questions.get(stage.phases[0].question_ref)
            if (
                not isinstance(prompts, list)
                or digest(prompts) != stage.phases[0].question_ref
            ):
                raise HTTPException(409, "本题公开材料暂不可读")
            try:
                result["questions"] = [
                    PublicQuestion.model_validate(prompt).model_dump(
                        include={"title", "body"}
                    )
                    for prompt in prompts
                ]
            except (ValidationError, TypeError) as exc:
                raise HTTPException(409, "本题公开材料暂不可读") from exc
        return authoring.response(result)
