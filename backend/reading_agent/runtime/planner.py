"""Bounded model planning and explicit selection of registered evidence."""

from ..contracts import Action, Rejected
from ..llm.schemas import Answer


async def run_model(session, model, check_scope):
    scope = session.tools.prefix.scope
    calls = session.tools.calls
    if hasattr(model, "plan"):
        while session.remaining:
            calls.append("plan")
            raw = await model.plan(session.payload())
            check_scope(scope.book_id, scope.revision)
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
    check_scope(scope.book_id, scope.revision)
    result = Answer.model_validate(raw)
    ids = [item.id for item in result.items]
    if (result.status == "EVIDENCE") != bool(ids):
        raise Rejected("invalid_selection")
    return session.select_model(ids, groups)
