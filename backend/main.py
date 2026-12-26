import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import ReadingAgent
from .inference import Model, Strict, monitor
from .jobs import worker
from .storage import Store
from .text import MAX_BYTES, Problem

ROOT = Path(__file__).resolve().parent.parent


class Range(Strict):
    start: int
    end: int


class Version(Strict):
    revision: int


class Change(Version):
    view_offset: int | None = None
    cursor: int | None = None
    confirm: bool = False


class Selected(Version):
    selection: Range


class Lookup(Selected):
    before: int | None = None


class Find(Version):
    term: str = Field(min_length=1, max_length=24)


class Ask(Selected):
    question: str = Field(min_length=1, max_length=200)


class AgentQuestion(Version):
    book_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=0, description="GET /api/books 返回的当前阅读进度版本")
    question: str = Field(min_length=1, max_length=200, pattern=r"\S")


class AskByTerm(AgentQuestion):
    term: str = Field(min_length=1, max_length=24, pattern=r"^\S+$")


class AskBySelection(AgentQuestion):
    selection: Range = Field(description="已读正文的 Unicode 码点区间 [start, end)")


class Citation(Range):
    text: str
    kind: Literal["GUESS", "SELF_REPORT", "REPORTED", "QUOTE"]


class ToolStep(Strict):
    tool: Literal["search", "relations", "first", "previous"]
    source: str
    ids: list[str]


class AgentResult(Strict):
    book_id: str
    revision: int
    cursor: int
    intent: Literal["search", "relations", "first", "previous", "chain", "abstain"]
    engine: Literal["rules", "model"]
    status: Literal["RAW_ONLY", "EVIDENCE", "INSUFFICIENT"]
    items: list[Citation] = Field(max_length=3)
    tools: list[str]
    steps: list[ToolStep]
    fallback: str | None


class AgentReply(AgentResult):
    selection: Range


class ApiError(Strict):
    code: str


def create_app(directory=None, model=None, samples=None):
    @asynccontextmanager
    async def lifespan(app):
        nonlocal store, llm, agent
        llm = model
        if llm is None and os.getenv("ENABLE_INFERENCE") == "1":
            llm = Model()
        store = Store(
            Path(directory or os.getenv("DATA_DIR", ROOT / ".data")),
            os.getenv("PIPELINE_VERSION", "v1")
            + ("-model-" + os.getenv("MODEL_NAME", "local") if llm else "-rules"),
            samples if samples is not None else os.getenv("SEED_SAMPLES", "1") == "1",
        )
        app.state.store = store
        agent = ReadingAgent(store, llm)
        api.state.agent = agent
        tasks = [asyncio.create_task(worker(store, llm))]
        if llm:
            tasks.append(asyncio.create_task(monitor(llm)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if llm:
                await llm.close()
            store.db.close()

    store = llm = agent = None
    api = FastAPI(title="ChapterWise", lifespan=lifespan, docs_url=None, redoc_url=None)
    api.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )

    @api.middleware("http")
    async def local_only(request, call_next):
        if request.method == "POST" and request.url.path == "/api/books":
            size = request.headers.get("content-length", "0")
            if not size.isdecimal() or int(size) > MAX_BYTES + 65536:
                return JSONResponse({"code": "FILE_TOO_LARGE"}, 413)
        if request.method != "GET" and request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"code": "INVALID_ORIGIN"}, 403)
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @api.exception_handler(Problem)
    async def problem(_, exc):
        return JSONResponse({"code": exc.code}, exc.status)

    @api.exception_handler(sqlite3.Error)
    async def failure(_, exc):
        return JSONResponse({"code": "STORAGE_UNAVAILABLE"}, 503)

    @api.get("/api/health")
    async def health():
        store.db.execute("SELECT 1")
        return {"model": bool(llm and llm.ready), "database": True, "app": True}

    @api.get("/api/books")
    async def books():
        return store.books()

    @api.post("/api/books", status_code=201)
    async def upload(file: UploadFile):
        if file.size and file.size > MAX_BYTES:
            raise Problem("FILE_TOO_LARGE", 413)
        return store.add(Path(file.filename or "").name, await file.read(MAX_BYTES + 1))

    @api.delete("/api/books/{key}", status_code=204)
    async def delete(key: str):
        store.delete(key)
        return Response(status_code=204)

    @api.get("/api/books/{key}/page")
    async def page(
        key: str,
        start: int = 0,
        limit: int = Query(3000, ge=1, le=5000),
        chapter: int | None = None,
    ):
        meta = store.meta(key)
        idx = store.index(key)
        return dict(
            **idx.page(start, limit, chapter),
            book=meta,
            read_position=idx.position(meta["cursor"] - 1) if meta["cursor"] else None,
        )

    @api.patch("/api/books/{key}/progress")
    async def progress(key: str, data: Change):
        return store.progress(key, data)

    @api.post("/api/books/{key}/mentions")
    async def mentions(key: str, data: Lookup):
        tools = agent.tools(key, data.revision, data.selection)
        return dict(**tools.prefix.scope.fields(), **tools.mentions(data.before))

    def find_selection(key, revision, term):
        prefix = store.visible(key, revision)
        if any(c.isspace() for c in term):
            raise Problem()
        start = prefix.text.rfind(term)
        return None if start < 0 else Range(start=start, end=start + len(term))

    @api.post("/api/books/{key}/find")
    async def find(key: str, data: Find):
        return {"selection": find_selection(key, data.revision, data.term)}

    @api.get("/api/books/{key}/source")
    async def source(key: str, revision: int, start: int, end: int):
        prefix = store.visible(key, revision)
        if end - start > 3000:
            raise Problem()
        return dict(
            **prefix.scope.fields(),
            **prefix.excerpt(start, end, 160),
            **store.index(key).position(start),
        )

    @api.post("/api/books/{key}/ask", response_model=AgentResult)
    async def ask(key: str, data: Ask):
        return await agent.run(key, data.revision, data.selection, data.question)

    @api.post(
        "/api/agent/ask",
        tags=["Agent"],
        summary="按关键词或选区查询已读原文",
        responses={
            404: {"model": ApiError, "description": "书籍不存在或关键词在已读范围内未命中"},
            409: {"model": ApiError, "description": "阅读进度已更改，请刷新书架"},
            422: {"description": "请求字段或选区无效"},
            503: {"model": ApiError, "description": "本机存储暂不可用"},
        },
    )
    async def ask_agent(data: AskByTerm | AskBySelection) -> AgentReply:
        """term 与 selection 二选一。关键词定位到已读范围内最后一次出现。
        返回实际选区、工具步骤和最多三条原文。证据不足时返回 INSUFFICIENT 和空引文。
        """
        if isinstance(data, AskByTerm):
            selection = find_selection(data.book_id, data.revision, data.term)
            if selection is None:
                raise Problem("TERM_NOT_FOUND", 404)
        else:
            selection = data.selection
        result = await agent.run(data.book_id, data.revision, selection, data.question)
        return AgentReply(selection=selection, **result)

    @api.post("/api/books/{key}/relations")
    async def relations(key: str, data: Selected):
        tools = agent.tools(key, data.revision, data.selection)
        return dict(**tools.prefix.scope.fields(), items=tools.relations())

    @api.get("/api/books/{key}/analysis")
    async def analysis(key: str, revision: int):
        return dict(
            **store.analysis(key, revision),
            model=bool(llm and llm.ready),
            revision=revision,
            book_id=key,
        )

    @api.post("/api/books/{key}/analysis/retry", status_code=202)
    async def retry(key: str, data: Version):
        store.retry(key, data.revision)
        return await analysis(key, data.revision)

    api.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True, check_dir=False))
    return api


app = create_app()
