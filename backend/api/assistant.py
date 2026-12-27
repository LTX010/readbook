"""Ask, look up literal matches and inspect background analysis."""

from fastapi import APIRouter, Request

from ..reading_agent.llm.external import ExternalModel
from ..reading_agent.tasks import profile
from ..text import Problem
from .schemas import Ask, Find, Lookup, Selected, Version

router = APIRouter()


def model_status(llm):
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


@router.post("/api/books/{key}/mentions")
async def mentions(request: Request, key: str, data: Lookup):
    tools = request.app.state.agent.tools(key, data.revision, data.selection)
    return profile.mentions(tools, data.before)


@router.post("/api/books/{key}/find")
async def find(request: Request, key: str, data: Find):
    store = request.app.state.store
    prefix = store.visible(key, data.revision)
    if any(c.isspace() for c in data.term):
        raise Problem()
    start = prefix.text.rfind(data.term)
    return {"selection": None if start < 0 else {"start": start, "end": start + len(data.term)}}


@router.post("/api/books/{key}/ask")
async def ask(request: Request, key: str, data: Ask):
    return await request.app.state.agent.run(key, data.revision, data.selection, data.question)


@router.post("/api/books/{key}/relations")
async def relations(request: Request, key: str, data: Selected):
    tools = request.app.state.agent.tools(key, data.revision, data.selection)
    return profile.relationships(tools)


@router.get("/api/books/{key}/analysis")
async def analysis(request: Request, key: str, revision: int):
    store = request.app.state.store
    return dict(
        **store.analysis(key, revision),
        **model_status(request.app.state.model),
        agent_version=request.app.state.agent.version,
        profiles=request.app.state.portraits is not None,
        revision=revision,
        book_id=key,
    )


@router.post("/api/books/{key}/analysis/retry", status_code=202)
async def retry(request: Request, key: str, data: Version):
    store = request.app.state.store
    store.retry(key, data.revision)
    return await analysis(request, key, data.revision)
