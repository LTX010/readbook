"""Bounded model planning and explicit selection of registered evidence."""

from ..contracts import Action, Rejected
from ..guardrails.scope import ScopeGuard
from ..llm.provider import Selector
from ..llm.schemas import Answer


async def run_model(session, model: Selector, guard: ScopeGuard):
    calls = session.tools.calls
    if hasattr(model, "plan"):
        while session.remaining:
            calls.append("plan")
            raw = await model.plan(session.payload())
            guard.recheck()
            action = Action.model_validate(raw)
            if action.tool == "finish":
                if action.source or action.term:
                    raise Rejected("invalid_action")
                break
            if session.repeats_root_search(action):
                break
            session.execute(action)
    else:
        # Selection-only adapters use one bounded search.
        session.execute(Action(tool="search"), single=True)
    if not session.spans:
        return []
    calls.append("select")
    payload, groups = session.selection_payload()
    raw = await model.choose(payload)
    guard.recheck()
    result = Answer.model_validate(raw)
    ids = [item.id for item in result.items]
    if (result.status == "EVIDENCE") != bool(ids):
        raise Rejected("invalid_selection")
    return session.select_model(ids, groups)
