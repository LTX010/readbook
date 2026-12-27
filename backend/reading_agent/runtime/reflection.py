"""Review model-selected evidence and validate requests for one bounded follow-up."""

from ..contracts import EvidenceGroup, Rejected, ReviewResult
from ..guardrails.budget import MAX_REPLANS
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..llm.schemas import Analysis, Reflection
from .planner import task_payload


def review_selection(selected: set[str], groups: dict[str, EvidenceGroup]) -> ReviewResult:
    if not selected:
        return ReviewResult("abstain")
    for group in groups.values():
        if selected.intersection(group) and not selected.issuperset(group):
            return ReviewResult(
                "incomplete_selection", tuple(i for i in group if i not in selected)
            )
    return ReviewResult("complete")


async def analyze(session, model: AutonomousModel, guard: ScopeGuard) -> Analysis:
    session.tools.calls.append("analyze")
    raw = await model.analyze(task_payload(session))
    guard.recheck()
    result = Analysis.model_validate(raw)
    if len(result.support) != len(session.plan.goals):
        raise Rejected("invalid_selection")
    for ids in result.support:
        if len(ids) != len(set(ids)) or not set(ids) <= session.spans.keys():
            raise Rejected("invalid_selection")
    return result


async def reflect(session, model: AutonomousModel, guard: ScopeGuard, analysis: Analysis):
    """Reflect only on registered evidence. No hidden additional retrieval."""
    session.tools.calls.append("reflect")
    payload, groups = session.selection_payload()
    can_replan = bool(
        session.remaining
        and session.replans < MAX_REPLANS
        and (session.tools.term or session.spans)
    )
    raw = await model.reflect(
        {
            **payload,
            "goals": list(session.plan.goals),
            "support": analysis.model_dump()["support"],
            "can_replan": can_replan,
        }
    )
    guard.recheck()
    decision = Reflection.model_validate(raw)
    # An explicit stop must never be turned into an answer by fallback.
    if decision.status in {"INSUFFICIENT", "CONFLICT"}:
        return None, []
    if decision.status == "REPLAN":
        if (
            decision.items
            or not decision.missing_goal
            or decision.missing_goal > len(analysis.support)
        ):
            raise Rejected("invalid_selection")
        if decision.source and decision.source not in session.spans:
            raise Rejected("invalid_action")
        if not can_replan or (not decision.source and not session.tools.term):
            return None, []
        return decision, []
    if decision.source or decision.missing_goal is not None:
        raise Rejected("invalid_selection")
    if not decision.items:
        raise Rejected("invalid_selection")
    session.tools.calls.append("select")
    spans = session.select_model([item.id for item in decision.items], groups)
    # Each subtask needs direct support among the explicitly selected passages.
    chosen = {i for i, span in session.spans.items() if span in spans}
    if not all(chosen.intersection(ids) for ids in analysis.support):
        return None, []
    return None, spans
