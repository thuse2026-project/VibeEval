"""Private authoring tasks and individually retriable package imports."""

import hashlib
import time
from io import BytesIO
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.admin.authoring_binding import bind_import
from app.admin.authoring_package import (
    MAX_UPLOAD,
    PackageError,
    PackageManifest,
    question_version_id,
    read_package,
)
from app.admin.paper_binding import PaperBindingError, resolve_bound_versions
from app.admin.router import current_session
from app.authoring.skill import KIT_FILES, SKILL
from app.core.security import require_browser_header
from app.db.models import AuthoringDraft, AuthoringItem, AuthoringTask
from app.exams.postgres import PostgresEntryStore

router = APIRouter(
    prefix="/api/v1/admin/r2/authoring",
    dependencies=[Depends(current_session), Depends(require_browser_header)],
)
PRIVATE = {"Cache-Control": "no-store"}
ARCHIVE_WARNING = "题目归档与版本不匹配，请联系维护人员核对后重新校验。"


class CreateTask(BaseModel):
    request_key: UUID


def factory(request):
    entry = request.app.state.entry
    if not isinstance(entry, PostgresEntryStore):
        raise HTTPException(503, "出题任务需要共享数据库")
    return entry.factory


def owned_task(db, task_id, examiner, *, lock=False):
    query = select(AuthoringTask).where(
        AuthoringTask.task_id == task_id, AuthoringTask.creator == examiner
    )
    task = db.scalar(query.with_for_update() if lock else query)
    if task is None:
        raise HTTPException(404, "出题任务不存在")
    return task


def task_summary(task):
    return {"id": task.task_id, "created_at": task.created_at}


def bound_stages(db, items):
    """Batch check only the current examiner's successfully bound imports."""
    ready = {
        question_version_id(item.content_sha256)
        for item in items
        if item.content_sha256
        and item.status == "imported"
        and item.binding_status == "ready"
    }
    return resolve_bound_versions(db, ready) if ready else {}


def ready_stages(db, items, resources):
    """Show a newly published version only while it can pass room admission.

    Check the owner's requested images in one bounded call. Keep older PR #19
    providers on their own binding path. No availability cache across requests.
    """
    from app.admin.papers import check_archived_resources
    from app.db.models import PaperVersionBinding
    from app.sandbox.runtime import SandboxOperationFailed

    stages = bound_stages(db, items)
    candidates = {
        v: s for v, s in stages.items() if s and s.task_version.startswith("auth-")
    }
    if not candidates:
        return stages
    bulk = getattr(getattr(resources, "sandbox", None), "check_paper_images", None)
    available = None
    if callable(bulk):
        images = db.scalars(
            select(PaperVersionBinding.spec["image_ref"].as_string()).where(
                PaperVersionBinding.question_version_id.in_(candidates)
            )
        )
        refs = {
            img
            for img in images
            if isinstance(img, str) and img.startswith("sha256:") and len(img) == 71
        }
        try:
            available = set(bulk(sorted(refs)))
        except (TimeoutError, OSError, SandboxOperationFailed):
            available = set()
    for version, stage in candidates.items():
        try:
            check_archived_resources(
                db, resources, (stage,), available_images=available
            )
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            stages[version] = None
    return stages


def item_summaries(db, items, resources):
    items = list(items)
    stages = ready_stages(db, items, resources)
    return [_item_summary(item, stages) for item in items]


def _item_summary(item, stages):
    version = question_version_id(item.content_sha256)
    ready = item.status == "imported" and item.binding_status == "ready"
    # Report a damaged binding without overwriting the stored import or adopting
    # a different task's ready status. A restored archive is visible immediately.
    unavailable = ready and not stages.get(version)
    return {
        "task_id": item.task_id,
        "item_key": item.item_key,
        "title": item.title,
        "kind": item.kind,
        "repository": item.repository,
        "source_version": item.source_version,
        "status": item.status,
        "binding_status": "failed" if unavailable else item.binding_status,
        "selectable": ready and not unavailable,
        "question_version_id": version,
        "message": ARCHIVE_WARNING if unavailable else item.message,
    }


@router.get("")
def list_tasks(request: Request, examiner=Depends(current_session)):
    with factory(request)() as db:
        tasks = db.scalars(
            select(AuthoringTask)
            .where(AuthoringTask.creator == examiner.username)
            .order_by(AuthoringTask.created_at.desc(), AuthoringTask.task_id)
        ).all()
        items = db.scalars(
            select(AuthoringItem)
            .join(AuthoringTask)
            .where(
                AuthoringTask.creator == examiner.username,
                AuthoringItem.status.in_(("imported", "failed")),
            )
            .order_by(AuthoringItem.updated_at.desc(), AuthoringItem.item_key)
        ).all()
        summaries = {
            t.task_id: {**task_summary(t), "titles": [], "imported": 0, "failed": 0}
            for t in tasks
        }
        for item in items:
            summary = summaries.get(item.task_id)
            if summary is not None:
                summary[item.status] += 1
                if len(summary["titles"]) < 3 and item.title:
                    summary["titles"].append(item.title)
        from app.authoring.records import enabled

        if db.get_bind().dialect.name == "postgresql":
            drafts = db.scalars(
                select(AuthoringDraft)
                .join(AuthoringTask)
                .where(
                    AuthoringTask.creator == examiner.username,
                )
                .order_by(AuthoringDraft.updated_at.desc())
            )
            for draft in drafts:
                summary = summaries[draft.task_id]
                if draft.status != "local":
                    summary["studio"] = True
                if draft.status == "published" or (
                    draft.status == "local"
                    and any(
                        item.item_key == draft.item_key
                        and item.task_id == draft.task_id
                        for item in items
                    )
                ):
                    continue
                summary["drafts"] = summary.get("drafts", 0) + 1
                if len(summary["titles"]) < 3:
                    summary["titles"].append(draft.title)
        return response(
            {
                **({"online": True} if enabled() else {}),
                "tasks": list(summaries.values()),
                "questions": item_summaries(
                    db,
                    (i for i in items if i.status == "imported"),
                    request.app.state.stage_resources,
                ),
            }
        )


@router.post("", status_code=201)
def create_task(body: CreateTask, request: Request, examiner=Depends(current_session)):
    db_factory = factory(request)
    digest = hashlib.sha256(
        f"{examiner.username}\0{body.request_key}".encode()
    ).hexdigest()
    task_id = f"author_{digest[:32]}"
    now = int(time.time())
    try:
        with db_factory.begin() as db:
            task = db.get(AuthoringTask, task_id)
            if task is None:
                task = AuthoringTask(
                    task_id=task_id, creator=examiner.username, created_at=now
                )
                db.add(task)
            elif task.creator != examiner.username:
                raise HTTPException(409, "请重新创建出题任务")
            result = task_summary(task)
    except IntegrityError:
        with db_factory() as db:
            result = task_summary(owned_task(db, task_id, examiner.username))
    return response(result, status=201)


@router.get("/kit")
def download_kit():
    from zipfile import ZIP_DEFLATED, ZipFile

    buffer = BytesIO()
    try:
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for name in KIT_FILES:
                archive.write(SKILL / name, f"vibeeval-question-authoring/{name}")
    except FileNotFoundError as error:
        raise HTTPException(503, "命题 Skill 暂未随服务发布") from error
    return zip_response(buffer.getvalue(), "vibeeval-question-authoring.zip")


@router.get("/{task_id}")
def detail(task_id: str, request: Request, examiner=Depends(current_session)):
    with factory(request)() as db:
        task = owned_task(db, task_id, examiner.username)
        from app.authoring.records import enabled

        items = db.scalars(
            select(AuthoringItem)
            .where(AuthoringItem.task_id == task_id)
            .order_by(AuthoringItem.updated_at, AuthoringItem.item_key)
        )
        return response(
            {
                **task_summary(task),
                **({"online": True} if enabled() else {}),
                "items": item_summaries(db, items, request.app.state.stage_resources),
            }
        )


def _try_binding(db, app, item, manifest, fingerprint, data):
    item.binding_status = "pending"
    item.message = "已存入私有题库，等待运行资源与评分接入"
    try:
        with db.begin_nested():
            stage = bind_import(db, app, manifest, fingerprint, data)
    except PaperBindingError as error:
        if error.code in {"MATERIAL_MISMATCH", "VERSION_CONFLICT"}:
            item.binding_status = "failed"
        item.message = (
            ARCHIVE_WARNING
            if error.field == "binding.archive"
            else f"题目资源绑定未完成（{error.code} · {error.field}）"
        )
    else:
        if stage is not None:
            bound_item(item)


def bound_item(item):
    item.binding_status = "ready"
    item.message = "运行资源与评分已绑定，可以组卷。"


def store_item(db, manifest, fingerprint, data, checksum, message=None):
    """Caller holds task lock and has checked task, package and conflicts."""
    task_id = manifest.task_id
    item = db.get(AuthoringItem, (task_id, manifest.item_key))
    if item is not None and item.status == "imported":
        raise HTTPException(409, "此题已入库，不能覆盖")
    if item is None:
        item = AuthoringItem(
            task_id=task_id,
            item_key=manifest.item_key,
            title=manifest.item_key,
            kind="",
            repository="",
            source_version="",
        )
        db.add(item)
    if isinstance(manifest, PackageManifest):
        item.title = manifest.title
        item.kind = manifest.kind
        item.repository = manifest.repository
        item.source_version = manifest.source_version
    item.status = "failed" if message else "imported"
    item.message = message or "已存入私有题库，等待运行资源与评分接入"
    item.package_sha256 = checksum if message is None else None
    item.package = data if message is None else None
    item.content_sha256 = fingerprint
    item.updated_at = int(time.time())
    item.binding_status = "pending"
    return item


def store_upload(db_factory, task_id, examiner, data, app):
    with db_factory() as db:
        owned_task(db, task_id, examiner)
    message = None
    fingerprint = None
    try:
        manifest, fingerprint = read_package(data)
    except PackageError as error:
        if error.manifest is None:
            raise HTTPException(422, str(error)) from error
        manifest, message = error.manifest, str(error)

    if manifest.task_id != task_id:
        raise HTTPException(422, "此题目包属于另一出题任务，请回到对应任务上传")

    checksum = hashlib.sha256(data).hexdigest()
    with db_factory.begin() as db:
        owned_task(db, task_id, examiner, lock=True)
        item = db.get(AuthoringItem, (task_id, manifest.item_key))
        draft = (
            db.get(AuthoringDraft, (task_id, manifest.item_key))
            if db.get_bind().dialect.name == "postgresql"
            else None
        )
        if draft and draft.status not in ("published", "local"):
            raise HTTPException(409, "此题正在在线命题，请先转到本地或更换题号")
        if item is not None and item.status == "imported":
            if checksum != item.package_sha256:
                raise HTTPException(409, "此题已入库。创建另一道题时请使用新的题目编号")
            if not item.content_sha256 and fingerprint:
                item.content_sha256 = fingerprint
            if fingerprint and item.binding_status != "ready":
                _try_binding(db, app, item, manifest, fingerprint, data)
            return item_summaries(db, [item], app.state.stage_resources)[0]
        item = store_item(db, manifest, fingerprint, data, checksum, message)
        if fingerprint:
            _try_binding(db, app, item, manifest, fingerprint, data)
        return item_summaries(db, [item], app.state.stage_resources)[0]


@router.post("/{task_id}/items")
async def upload(task_id: str, request: Request, examiner=Depends(current_session)):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "题目 ZIP 不得超过 1 MiB")
        data.extend(chunk)
    item = await run_in_threadpool(
        store_upload,
        factory(request),
        task_id,
        examiner.username,
        bytes(data),
        request.app,
    )
    return response(item, status=422 if item["status"] == "failed" else 200)


@router.get("/{task_id}/items/{item_key}/package")
def download_item(
    task_id: str, item_key: str, request: Request, examiner=Depends(current_session)
):
    with factory(request)() as db:
        owned_task(db, task_id, examiner.username)
        item = db.get(AuthoringItem, (task_id, item_key))
        if item is None or item.package is None:
            raise HTTPException(404, "暂无可下载的题目包")
        return zip_response(item.package, f"{item.item_key}.zip")


def response(data, *, status=200):
    from fastapi.responses import JSONResponse

    return JSONResponse(data, status_code=status, headers=PRIVATE)


def zip_response(data, filename):
    return Response(
        data,
        media_type="application/zip",
        headers={
            **PRIVATE,
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
