import asyncio
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import ReadingAgent, configured_version
from .api import assistant, profile, reader
from .api.schemas import Ask, Change, Find, Lookup, Range, Selected, Version
from .inference import monitor
from .jobs import worker
from .portrait import PortraitProvider, Portraits
from .reading_agent.llm.external import ExternalModel, load_external_model
from .reading_agent.llm.sglang import Model
from .storage import Store
from .text import MAX_BYTES, Problem

ROOT = Path(__file__).resolve().parent.parent

__all__ = ["Ask", "Change", "Find", "Lookup", "Range", "Selected", "Version", "app", "create_app"]


def create_app(
    directory=None,
    model=None,
    samples=None,
    *,
    agent_version=None,
    portrait_provider: PortraitProvider | None = None,
):
    profiles = os.getenv("ENABLE_PROFILE", "1") == "1"

    @asynccontextmanager
    async def lifespan(app):
        version = configured_version(agent_version)
        llm = model
        if llm is None:
            mode = os.getenv("ENABLE_INFERENCE", "1")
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
        app.state.model = llm
        app.state.agent = ReadingAgent(store, llm, version=version)
        app.state.portraits = Portraits(store, portrait_provider) if profiles else None
        tasks = [asyncio.create_task(worker(store, background))]
        if background:
            tasks.append(asyncio.create_task(monitor(background)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if app.state.portraits:
                await app.state.portraits.close()
            if llm:
                await llm.close()
            store.db.close()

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

    @api.get("/api/health")
    async def health():
        api.state.store.db.execute("SELECT 1")
        return {
            **assistant.model_status(api.state.model),
            "agent_version": api.state.agent.version,
            "database": True,
            "app": True,
        }

    api.include_router(reader.router)
    api.include_router(assistant.router)
    if profiles:
        api.include_router(profile.router)
    api.mount("/", StaticFiles(directory=ROOT / "frontend/dist", html=True, check_dir=False))
    return api


app = create_app()
