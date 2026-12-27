"""One deadline and one clean fallback for the profile task."""

import asyncio
from time import monotonic

from ..guardrails.budget import REQUEST_SECONDS
from ..guardrails.scope import ScopeGuard
from ..llm.external import ExternalModel
from ..tasks.profile import PROMPT, ProfileSelection, ProfileSession
from .fallback import MODEL_FAILURES, failure_code


async def choose(model, payload):
    if isinstance(model, ExternalModel):
        response = await model._request(ProfileSelection, PROMPT, payload)
    else:
        request = getattr(model, "foreground", None) or model.request
        response = await request(ProfileSelection, PROMPT, payload, 256)
    return ProfileSelection.model_validate(response)


async def build_card(agent, key, data):
    deadline = monotonic() + REQUEST_SECONDS
    tools = agent.tools(key, data.revision, data.selection)
    scope = tools.prefix.scope
    guard = ScopeGuard(scope, agent.store.meta)
    model = agent.model
    external = isinstance(model, ExternalModel)
    enabled = model is not None and (data.use_external if external else hasattr(model, "request"))
    session = ProfileSession(tools, data.candidate)
    engine, fallback = "rules", None
    card = None
    if session.spans and enabled and model.ready:
        try:
            with guard.activate():
                async with asyncio.timeout(deadline - monotonic()):
                    if monotonic() >= deadline:
                        raise TimeoutError
                    guard.recheck()
                    tools.calls.append("select")
                    selected = await choose(model, session.payload())
                    guard.recheck()
                    card = session.materialize(selected, model=True)
                    if monotonic() >= deadline:
                        raise TimeoutError
                    engine = "model"
        except MODEL_FAILURES as exc:
            guard.recheck()
            fallback = failure_code(exc)
            tools = agent.tools(key, data.revision, data.selection)
            tools.calls.append("fallback")
            session = ProfileSession(tools, data.candidate)
            card = None
    elif session.spans and enabled:
        fallback = "unavailable"
    if card is None:
        card = session.materialize(session.rules())
    guard.recheck()
    return scope, dict(
        **scope.fields(),
        **card,
        engine=engine,
        fallback=fallback,
        tools=tools.calls,
        steps=session.steps,
        external=external,
        candidate=data.candidate,
        selection=data.selection.model_dump(),
    )
