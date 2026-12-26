import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import ReadingAgent
from .external import ExternalModel, load_external_model
from .inference import Model, Strict, monitor
from .jobs import worker
from .portrait import Portraits, configured_service
from .profile import ProfileTask
from .storage import Store
from .text import MAX_BYTES, Problem, Snapshot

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
    auto_chapter: int | None = Field(default=None, ge=1)


class Selected(Version):
    selection: Range


class CharacterRequest(Selected):
    candidate: int | None = Field(default=None, ge=0)


class ProfileRequest(CharacterRequest):
    use_external: bool = False


class PortraitRequest(CharacterRequest):
    service: str
    profile_ref: str | None = Field(default=None, max_length=64)


class Lookup(Selected):
    before: int | None = None


class Find(Version):
    term: str = Field(min_length=1, max_length=24)


class Ask(Version):
    selection: Range | None = None
    question: str = Field(min_length=1, max_length=200)


def create_app(directory=None, model=None, samples=None):
    @asynccontextmanager
    async def lifespan(app):
        nonlocal store, llm, agent
        llm = model
        if llm is None:
            mode = os.getenv("ENABLE_INFERENCE", "0")
            if mode == "1":
                llm = Model()
            elif mode == "external":
                llm = load_external_model(ROOT / "llm.local.toml")
        # The queue may cover the entire read prefix. Never send it to a remote API.
        background = None if isinstance(llm, ExternalModel) else llm
        store = Store(
            Path(directory or os.getenv("DATA_DIR", ROOT / ".data")),
            os.getenv("PIPELINE_VERSION", "v1")
            + ("-model-" + os.getenv("MODEL_NAME", "local") if background else "-rules"),
            samples if samples is not None else os.getenv("SEED_SAMPLES", "1") == "1",
        )
        app.state.store = store
        app.state.portraits = Portraits(store, configured_service())
        agent = ReadingAgent(store, llm)
        api.state.agent = agent
        tasks = [asyncio.create_task(worker(store, background))]
        if background:
            tasks.append(asyncio.create_task(monitor(background)))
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
    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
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

    def model_status():
        if llm is None:
            state = "disabled"
        elif llm.ready is None:
            state = "connecting"
        else:
            state = "ready" if llm.ready else "unavailable"
        return {
            "model": state == "ready",
            "model_state": state,
            "external": isinstance(llm, ExternalModel),
        }

    @api.get("/api/health")
    async def health():
        store.db.execute("SELECT 1")
        return {**model_status(), "database": True, "app": True}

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
        api.state.portraits.forget(key)
        return Response(status_code=204)

    @api.get("/api/books/{key}/contents")
    async def contents(key: str):
        return {"titles": store.index(key).chapter_titles()}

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
            unread_chapter=idx.position(meta["cursor"])["chapter"]
            if meta["cursor"] < meta["n_chars"]
            else None,
        )

    @api.patch("/api/books/{key}/progress")
    async def progress(key: str, data: Change):
        result = store.progress(key, data)
        if result["revision"] != data.revision:
            api.state.portraits.forget(key)
        if data.auto_chapter is not None:
            result["read_position"] = store.index(key).position(result["cursor"] - 1)
        return result

    async def character(key: str, data: ProfileRequest | PortraitRequest):
        portraits = api.state.portraits
        generate = isinstance(data, PortraitRequest)
        scope = Snapshot(key, data.revision, store.meta(key, data.revision)["cursor"])
        binding = (scope, data.selection.start, data.selection.end, data.candidate)
        external = isinstance(llm, ExternalModel)
        if generate and data.profile_ref:
            card = portraits.reviewed(binding, data.profile_ref)
        else:
            task = ProfileTask(
                data.candidate, allow_model=not generate and (not external or data.use_external)
            )
            card = await agent.run(key, data.revision, data.selection, task)
            if card["engine"] == "model" and card["appearance"]:
                card["profile_ref"] = portraits.remember(binding, card)
        image = await portraits.resolve(scope, card, data.candidate, generate)
        return {**card, "image": image, "service": portraits.mode, "external": external}

    @api.post("/api/books/{key}/profile")
    async def get_profile(key: str, data: ProfileRequest):
        return await character(key, data)

    @api.post("/api/books/{key}/profile/portrait")
    async def generate_portrait(key: str, data: PortraitRequest):
        if data.service != api.state.portraits.mode:
            raise Problem("PORTRAIT_CONFIG_CHANGED", 422)
        return await character(key, data)

    @api.post("/api/books/{key}/mentions")
    async def mentions(key: str, data: Lookup):
        tools = agent.tools(key, data.revision, data.selection)
        return dict(**tools.prefix.scope.fields(), **tools.mentions(data.before))

    @api.post("/api/books/{key}/find")
    async def find(key: str, data: Find):
        prefix = store.visible(key, data.revision)
        if any(c.isspace() for c in data.term):
            raise Problem()
        start = prefix.text.rfind(data.term)
        return {"selection": None if start < 0 else {"start": start, "end": start + len(data.term)}}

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

    @api.post("/api/books/{key}/ask")
    async def ask(key: str, data: Ask):
        return await agent.run(key, data.revision, data.selection, data.question)

    @api.post("/api/books/{key}/relations")
    async def relations(key: str, data: Selected):
        tools = agent.tools(key, data.revision, data.selection)
        return dict(**tools.prefix.scope.fields(), items=tools.relations())

    @api.get("/api/books/{key}/analysis")
    async def analysis(key: str, revision: int):
        return dict(
            **store.analysis(key, revision),
            **model_status(),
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
