"""Owner-only authoring studio. Only accept platform IDs and typed proposals."""

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.admin.authoring import PRIVATE, factory, owned_task, response
from app.admin.router import current_session
from app.authoring import preflight, pricing, records, source_gate, sources
from app.core.security import require_browser_header
from app.db.models import AuthoringEvent, AuthoringSource


def available(request: Request):
    if (
        request.method == "GET"
        or request.method == "PATCH"
        or request.url.path.endswith("/cancel")
    ):
        return
    records.check(records.enabled(), "在线命题已暂停，可以查看草稿或使用本地命题", 403)


router = APIRouter(
    prefix="/api/v1/admin/r2/authoring/{task_id}",
    dependencies=[
        Depends(current_session),
        Depends(require_browser_header),
        Depends(available),
    ],
)
Q = "/drafts/{item_key}"


async def limited(request, limit):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "上传内容超过限制，请缩小范围")
        data.extend(chunk)
    return bytes(data)


def payload(schema, limit=128 * 1024):
    # Validate after authenticating, bound even chunked bodies, never echo the input
    # (a GitHub token or private source may be in the rejected request).
    async def read(request: Request):
        raw = await limited(request, limit)
        try:
            return schema.model_validate_json(raw)
        except ValidationError as exc:
            error = exc.errors(include_input=False, include_context=False)[0]
            detail = (
                error["msg"].removeprefix("Value error, ")
                if error["type"] == "value_error"
                else "请检查字段、格式和长度"
            )
            raise HTTPException(422, detail) from None

    return Depends(read)


def task_owner(request: Request, task_id: str, examiner=Depends(current_session)):
    with factory(request)() as db:
        owned_task(db, task_id, examiner.username)
    return examiner.username


@router.get("/studio")
def studio(task_id: str, request: Request, examiner=Depends(current_session)):
    with factory(request)() as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        result = records.job_task(db, examiner.username, task_id)
        result["sequence"] = records.last_event(db, task_id)
        return response(result)


@router.get("/usage")
def usage(request: Request, task_id: str, owner=Depends(task_owner)):
    with factory(request)() as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return response(
            dict(
                fees=records.expense_report(db, task_id),
                models=pricing.menu(),
                sequence=records.last_event(db, task_id),
            )
        )


@router.get("/sources")
def catalogue(request: Request, owner=Depends(task_owner)):
    with factory(request)() as db:
        rows = db.scalars(
            select(AuthoringSource)
            .where(AuthoringSource.creator == owner)
            .order_by(AuthoringSource.created_at.desc(), AuthoringSource.id)
            .limit(100)
        )
        return response({"sources": [sources.summary(r) for r in rows]})


def register(db_factory, owner, repository, raw, version=None, private=False):
    row = sources.source(owner, repository, raw, version, private=private)
    with db_factory.begin() as db:
        db.add(row)
        result = sources.summary(row, include_files=True)
    return response(result, status=201)


@router.post("/sources")
async def upload_source(
    request: Request,
    repository: str = Query(min_length=1, max_length=150),
    owner=Depends(task_owner),
):
    raw = await limited(request, sources.ARCHIVE_BYTES)
    return await run_in_threadpool(register, factory(request), owner, repository, raw)


@router.post("/github")
def github(
    request: Request, owner=Depends(task_owner), body=payload(sources.Github, 4096)
):
    repo, version, raw = sources.fetch_github(body)
    return register(factory(request), owner, repo, raw, version, body.token is not None)


@router.get("/sources/{source_id}")
def source_info(request: Request, source_id: str, owner=Depends(task_owner)):
    with factory(request)() as db:
        return response(
            sources.summary(
                records.source_for(db, owner, source_id), include_files=True
            )
        )


@router.post("/sources/{source_id}/preflight")
def check_source(
    request: Request,
    source_id: str,
    owner=Depends(task_owner),
    body=payload(preflight.ScopeCheck),
):
    with factory(request)() as db:
        row = records.source_for(db, owner, source_id)
        files = sources.selected(row, body.files)
        inventory = tuple(row.manifest["files"])
    result = preflight.assess(body.kind, files, body.writable)
    suggested = source_gate.suggestions(files, inventory)
    if suggested:
        result.update(suggested_files=suggested[:20], level="needs_input")
    return response(result)


@router.get("/sources/{source_id}/file")
def read_file(
    request: Request,
    source_id: str,
    path: str = Query(max_length=240),
    owner=Depends(task_owner),
):
    with factory(request)() as db:
        row = records.source_for(db, owner, source_id)
        return response(
            {
                "path": path,
                "content": sources.selected(row, [path])[path],
                "sha256": row.manifest["files"][path],
            }
        )


@router.post("/drafts")
def add_draft(
    request: Request,
    task_id: str,
    examiner=Depends(current_session),
    body=payload(records.NewDraft),
):
    with factory(request).begin() as db:
        row = records.create_draft(db, examiner.username, task_id, body)
        return response(records.current(db, row), status=201)


@router.get(Q)
def detail(request: Request, task_id: str, item_key: str, owner=Depends(task_owner)):
    with factory(request)() as db:
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return response(records.current(db, records.get_draft(db, task_id, item_key)))


@router.post(Q + "/model")
def change_model(
    request: Request,
    task_id: str,
    item_key: str,
    examiner=Depends(current_session),
    body=payload(records.ModelChange, 2048),
):
    with factory(request).begin() as db:
        row = records.change_model(db, examiner.username, task_id, item_key, body)
        return response(records.current(db, row))


@router.get(Q + "/history/{revision}")
def history(
    request: Request,
    task_id: str,
    item_key: str,
    revision: int,
    owner=Depends(task_owner),
):
    records.check(revision > 0, "请指定有效修订号", 422)
    with factory(request)() as db:
        draft = records.get_draft(db, task_id, item_key)
        return response(
            {"revision": revision, "content": records.get_snapshot(db, draft, revision)}
        )


@router.patch(Q)
def edit(
    request: Request,
    task_id: str,
    item_key: str,
    examiner=Depends(current_session),
    body=payload(records.Change, 18 * 1024**2),
):
    records.check(
        records.enabled() or body.transfer == "local",
        "现有草稿仅可查阅、导出或转到本地",
        403,
    )
    with factory(request).begin() as db:
        row = records.edit(db, examiner.username, task_id, item_key, body)
        return response(records.current(db, row))


def queue(request, task_id, item_key, examiner, body):
    with factory(request).begin() as db:
        job = records.enqueue(db, examiner.username, task_id, item_key, body)
        return response(records.job_info(job), status=202)


@router.post(Q + "/runs")
def submit(
    request: Request,
    task_id: str,
    item_key: str,
    examiner=Depends(current_session),
    body=payload(records.Action),
):
    return queue(request, task_id, item_key, examiner, body)


@router.post(Q + "/decisions/{decision}/answer")
def answer(
    request: Request,
    task_id: str,
    item_key: str,
    decision: str,
    examiner=Depends(current_session),
    body=payload(records.Action),
):
    records.check(
        body.action == "draft" and body.decision_id == decision, "请确认当前方案", 422
    )
    return queue(request, task_id, item_key, examiner, body)


@router.post(Q + "/validate")
@router.post(Q + "/release")
def verify(
    request: Request,
    task_id: str,
    item_key: str,
    examiner=Depends(current_session),
    body=payload(records.Action),
):
    records.check(
        body.action == request.url.path.rsplit("/", 1)[-1], "请确认操作类型", 422
    )
    return queue(request, task_id, item_key, examiner, body)


@router.post(Q + "/runs/{job}/cancel")
def cancel(
    request: Request,
    task_id: str,
    item_key: str,
    job: str,
    examiner=Depends(current_session),
):
    with factory(request).begin() as db:
        stopped = records.cancel(db, examiner.username, task_id, item_key, job)
        return response(records.job_info(stopped))


def batch(request, owner, task_id, after):
    examiner = current_session(request, request.app.state.auth)
    records.check(examiner.username == owner, "请重新登录", 401)
    with factory(request)() as db:
        owned_task(db, task_id, owner)
        rows = db.scalars(
            select(AuthoringEvent)
            .where(AuthoringEvent.task_id == task_id, AuthoringEvent.sequence > after)
            .order_by(AuthoringEvent.sequence)
            .limit(100)
        )
        return [
            dict(
                sequence=e.sequence,
                item_key=e.item_key,
                job_id=e.job_id,
                kind=e.kind,
                data={} if e.kind == "model" else e.data,
                created_at=e.created_at,
            )
            for e in rows
        ]


@router.get("/events")
async def events(
    request: Request,
    task_id: str,
    after: int = Query(0, ge=0, le=2147483647),
    owner=Depends(task_owner),
):
    if "text/event-stream" not in request.headers.get("accept", ""):
        return response(
            {"events": await run_in_threadpool(batch, request, owner, task_id, after)}
        )

    async def stream():
        cursor = after
        for tick in range(16):
            if await request.is_disconnected():
                return
            try:
                rows = await run_in_threadpool(batch, request, owner, task_id, cursor)
            except HTTPException:
                yield "event: closed\ndata: {}\n\n"
                return
            for row in rows:
                cursor = row["sequence"]
                yield f"id: {cursor}\ndata: {json.dumps(row, ensure_ascii=False)}\n\n"
            if len(rows) < 100:
                if tick % 5 == 0:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={**PRIVATE, "X-Accel-Buffering": "no"},
    )
