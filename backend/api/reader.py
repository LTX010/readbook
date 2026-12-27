"""Library, reading progress and on-demand source previews."""

from pathlib import Path

from fastapi import APIRouter, Query, Request, Response, UploadFile

from ..text import MAX_BYTES, Problem
from .schemas import Change

router = APIRouter()


@router.get("/api/books")
async def books(request: Request):
    store = request.app.state.store
    return store.books()


@router.post("/api/books", status_code=201)
async def upload(request: Request, file: UploadFile):
    store = request.app.state.store
    if file.size and file.size > MAX_BYTES:
        raise Problem("FILE_TOO_LARGE", 413)
    return store.add(Path(file.filename or "").name, await file.read(MAX_BYTES + 1))


@router.delete("/api/books/{key}", status_code=204)
async def delete(request: Request, key: str):
    store = request.app.state.store
    store.delete(key)
    return Response(status_code=204)


@router.get("/api/books/{key}/contents")
async def contents(request: Request, key: str):
    store = request.app.state.store
    return {"titles": store.index(key).chapter_titles()}


@router.get("/api/books/{key}/page")
async def page(
    request: Request,
    key: str,
    start: int = 0,
    limit: int = Query(3000, ge=1, le=24000),
    chapter: int | None = None,
):
    store = request.app.state.store
    meta = store.meta(key)
    idx = store.index(key)
    return dict(
        **idx.page(start, limit, chapter),
        book=meta,
        read_position=idx.position(meta["cursor"] - 1) if meta["cursor"] else None,
        unread_chapter=idx.position(meta["cursor"])["chapter"]
        if meta["cursor"] < meta["n_chars"]
        else None,
    )


@router.patch("/api/books/{key}/progress")
async def progress(request: Request, key: str, data: Change):
    store = request.app.state.store
    result = store.progress(key, data)
    if data.auto_chapter is not None:
        result["read_position"] = store.index(key).position(result["cursor"] - 1)
    return result


@router.get("/api/books/{key}/source")
async def source(request: Request, key: str, revision: int, start: int, end: int):
    store = request.app.state.store
    prefix = store.visible(key, revision)
    if end - start > 3000:
        raise Problem()
    return dict(
        **prefix.scope.fields(),
        **prefix.excerpt(start, end, 160),
        **store.index(key).position(start),
    )
