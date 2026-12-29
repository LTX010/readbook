"""Let the model choose each lookup within an immutable, request-local scope."""

from ..contracts import Rejected, Span, ToolAction
from ..guardrails.actions import ActionScope
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..llm.schemas import TaskPlan
from ..observations import observer
from ..tools.registry import READ_TOOLS, enabled_tools


def capabilities(names):
    return {name: READ_TOOLS[name] for name in names}


async def understand(session, model: AutonomousModel, guard: ScopeGuard):
    """Only a reader selection comes pre-bound. The model may leave the root empty."""
    tools = session.tools
    offered = enabled_tools()
    tools.calls.append("understand")
    if trace := observer.get():
        trace.call("understand")
        trace.options(offered, (), session.remaining)
    raw = await model.understand(
        {
            "question": session.question,
            "anchor": tools.term,
            "tools": offered,
            "capabilities": capabilities(offered),
            "remaining": session.remaining,
        }
    )
    session.checkpoint(guard)
    plan = TaskPlan.model_validate(raw)
    if trace:
        trace.validated(plan.intent)
    positions = {p.goal for p in plan.positions}
    if len(positions) != len(plan.positions) or any(i > len(plan.goals) for i in positions):
        raise Rejected("invalid_action")
    if tools.sel is None and plan.anchor:
        proposed = plan.anchor
        if proposed not in session.question or any(c.isspace() for c in proposed):
            raise Rejected("invalid_action")
        start = tools.prefix.text.rfind(proposed)
        if start >= 0:
            session.tools = tools.focus(Span(start, start + len(proposed)))
    session.plan = plan


def task_payload(session):
    return {
        **session.payload(),
        "goals": list(session.plan.goals),
        "intent": session.plan.intent,
        "positions": [p.model_dump() for p in session.plan.positions],
    }


async def plan_step(
    session,
    model: AutonomousModel,
    guard: ScopeGuard,
    goal: int,
    *,
    source=None,
    rewrite_only=False,
):
    """Authorize by route and live sources, never by question or goal phrasing."""
    session.checkpoint(guard)
    if not session.remaining:
        return None
    payload = {
        **task_payload(session),
        "goal": goal,
        "current_goal": session.plan.goals[goal - 1],
        "tools": enabled_tools(),
        "replan_source": source,
        "rewrite_only": rewrite_only,
    }
    access = ActionScope.from_context(payload)
    payload.update(
        tools=access.tools,
        capabilities=capabilities(access.tools),
        root_tools=access.root,
        source_tools=access.follow,
        allowed_sources=access.sources,
    )
    for i, hints in session.search_hints.items():
        payload["observations"][i]["query_terms"] = list(hints)
    session.tools.calls.append("replan" if source is not None else "plan")
    if trace := observer.get():
        trace.call("replan" if source is not None else "act")
        trace.options(access.root, access.follow, session.remaining)
    raw = await model.act(payload)
    session.checkpoint(guard)
    action = ToolAction.model_validate(raw)
    if trace:
        trace.validated(action.tool)
    access.check(action)
    return None if action.tool == "finish" else action
