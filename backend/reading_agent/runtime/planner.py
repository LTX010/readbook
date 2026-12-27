"""Translate a scoped request and accumulated evidence into the next tool action."""

from ..contracts import Rejected, Span, ToolAction
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..llm.schemas import TaskPlan
from ..tools.registry import READ_TOOLS


async def understand(session, model: AutonomousModel, guard: ScopeGuard):
    """A model may propose an anchor, but only the prefix can grant it."""
    tools = session.tools
    tools.calls.append("understand")
    raw = await model.understand(
        {
            "question": session.question,
            "anchor": tools.term,
            "tools": READ_TOOLS,
            "remaining": session.remaining,
        }
    )
    guard.recheck()
    plan = TaskPlan.model_validate(raw)
    if plan.anchor and tools.sel is None:
        if plan.anchor not in session.question or any(c.isspace() for c in plan.anchor):
            raise Rejected("invalid_action")
        start = tools.prefix.text.rfind(plan.anchor)
        if start >= 0:
            session.tools = tools.focus(Span(start, start + len(plan.anchor)))
    session.plan = plan


def task_payload(session):
    return {**session.payload(), "goals": list(session.plan.goals), "intent": session.plan.intent}


async def plan_step(session, model: AutonomousModel, guard: ScopeGuard, goal: int, *, source=None):
    """Ask for exactly one action. Goals never authorize arbitrary terms."""
    session.tools.calls.append("replan" if source is not None else "plan")
    tools = READ_TOOLS if session.tools.term or session.spans else ("search",)
    payload = {
        **task_payload(session),
        "goal": goal,
        "tools": tools,
        "replan_source": source,
    }
    raw = await model.act(payload)
    guard.recheck()
    action = ToolAction.model_validate(raw)
    if action.tool == "finish":
        if action.source or action.term:
            raise Rejected("invalid_action")
        return None
    if source is not None and action.source != source:
        raise Rejected("invalid_action")
    return action
