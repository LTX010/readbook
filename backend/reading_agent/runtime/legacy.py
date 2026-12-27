"""Compatibility loop for plan/choose and selection-only model adapters."""

from ..contracts import Action, Rejected
from ..guardrails.scope import ScopeGuard
from ..llm.provider import Planner, Selector
from ..llm.schemas import Answer
from ..observations import observer


def repeats_root_search(action, anchor, observations):
    """A repeated root search is a stop signal before explicit selection."""
    return (
        action.tool == "search"
        and not action.source
        and action.term in ("", anchor)
        and any(s["tool"] == "search" and not s["source"] for s in observations)
    )


async def run_legacy(session, model: Selector | Planner, guard: ScopeGuard):
    calls = session.tools.calls
    if isinstance(model, Planner):
        while session.remaining:
            calls.append("plan")
            payload = session.payload()
            if trace := observer.get():
                trace.call("plan")
            raw = await model.plan(payload)
            guard.recheck()
            action = Action.model_validate(raw)
            if trace:
                trace.validated(action.tool)
            if action.tool == "finish":
                if action.source or action.term:
                    raise Rejected("invalid_action")
                break
            if repeats_root_search(action, session.tools.term, session.observations):
                break
            session.execute(action)
    else:
        # Selection-only adapters use one bounded search.
        session.execute(Action(tool="search"), single=True)
    if not session.spans:
        return []
    if not isinstance(model, Selector):
        raise Rejected("invalid_response")
    calls.append("select")
    payload, groups = session.selection_payload()
    if trace := observer.get():
        trace.call("choose")
    raw = await model.choose(payload)
    guard.recheck()
    result = Answer.model_validate(raw)
    ids = [item.id for item in result.items]
    if trace:
        trace.validated(result.status)
        trace.selection(tuple(ids), tuple(groups.items()))
    if (result.status == "EVIDENCE") != bool(ids):
        raise Rejected("invalid_selection")
    return session.select_model(ids, groups)
