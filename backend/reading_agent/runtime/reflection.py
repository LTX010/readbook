"""Review complete candidate groups and request at most one independent correction."""

import os
from copy import deepcopy

from ..contracts import EvidenceGroup, Rejected, ReviewResult, ToolAction
from ..guardrails.budget import MAX_REPLANS
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..llm.schemas import Analysis, Reflection
from ..llm.sglang import Model
from ..observations import observer
from .planner import task_payload


def review_selection(
    selected: set[str], groups: dict[str, EvidenceGroup | tuple[str, ...]]
) -> ReviewResult:
    if not selected:
        return ReviewResult("abstain")
    if not groups:
        return ReviewResult("complete")
    candidates = []
    for group in groups.values():
        required = group.required_ids if isinstance(group, EvidenceGroup) else group
        if selected == set(required):
            return ReviewResult("complete")
        if selected < set(required):
            candidates.append(required)
    if len(candidates) != 1:
        return ReviewResult("unverified")
    return ReviewResult(
        "incomplete_selection",
        tuple(i for i in candidates[0] if i not in selected),
        allowed_actions=("reselect",)
        if all(isinstance(g, EvidenceGroup) for g in groups.values())
        else (),
    )


def search_enabled():
    return os.getenv("ENABLE_REVIEW_SEARCH") != "0"


async def review_search(session, model, guard):
    """Only the literal source approved by the coverage check can authorize this search."""
    session.checkpoint(guard)
    review = session.coverage
    source = review.source_ids[0]
    session.tools.calls.append("replan")
    payload = {
        **task_payload(session),
        "goal": len(session.plan.goals),
        "current_goal": session.plan.goals[-1],
        "tools": ("search",),
        "replan_source": source,
        "review": review.feedback(),
    }
    if trace := observer.get():
        trace.call("replan")
    raw = await model.act(payload)
    session.checkpoint(guard)
    action = ToolAction.model_validate(raw)
    if trace:
        trace.validated(action.tool)
    if action.tool == "finish" and not action.term and not action.source:
        return None
    if action.tool != "search" or action.source != source or not action.term:
        raise Rejected("invalid_action")
    return action


async def analyze(session, model: AutonomousModel, guard: ScopeGuard) -> Analysis:
    session.checkpoint(guard)
    session.tools.calls.append("analyze")
    payload = task_payload(session)
    if trace := observer.get():
        trace.call("analyze")
    raw = await model.analyze(payload)
    session.checkpoint(guard)
    result = Analysis.model_validate(raw)
    if trace:
        trace.validated("support")
    if len(result.support) != len(session.plan.goals):
        raise Rejected("invalid_selection")
    for ids in result.support:
        if len(ids) != len(set(ids)) or not set(ids) <= session.spans.keys():
            raise Rejected("invalid_selection")
    return result


async def _decision(session, model, guard, data, groups, operation):
    session.checkpoint(guard)
    session.tools.calls.append(operation)
    if trace := observer.get():
        trace.call(operation)
    raw = await model.reflect(deepcopy(data))
    session.checkpoint(guard)
    decision = Reflection.model_validate(raw)
    if trace:
        trace.validated(decision.status)
        trace.selection(tuple(i.id for i in decision.items), tuple(groups.items()))
    return decision


async def reflect(session, model: AutonomousModel, guard: ScopeGuard, analysis: Analysis):
    """A re-selection replaces the first result. It never merges two partial answers."""
    payload, groups = session.selection_payload()
    can_replan = bool(
        not groups
        and not session.corrections_closed
        and session.remaining
        and session.replans < MAX_REPLANS
        and search_enabled()
        and (session.tools.term or session.spans)
    )
    payload.update(
        goals=list(session.plan.goals),
        support=analysis.model_dump()["support"],
        can_replan=can_replan,
    )
    operation = "reflect"
    while True:
        decision = await _decision(session, model, guard, payload, groups, operation)
        if decision.status in {"INSUFFICIENT", "CONFLICT"}:
            # Preserve B's explicit stop behavior for its existing workflow.
            if groups and (decision.items or decision.source or decision.missing_goal is not None):
                raise Rejected("invalid_selection")
            code = "abstain" if decision.status == "INSUFFICIENT" else "conflict"
            session.record_review(operation, ReviewResult(code))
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
        if decision.source or decision.missing_goal is not None or not decision.items:
            raise Rejected("invalid_selection")
        session.tools.calls.append("select")
        spans, chosen = session.expand_selection([item.id for item in decision.items], groups)
        review = review_selection(chosen, groups)
        if review.code == "complete":
            if not all(chosen.intersection(ids) for ids in analysis.support):
                session.record_review(operation, ReviewResult("unverified"), reason="goal_support")
                return None, []
            return None, spans
        eligible = (
            review.code == "incomplete_selection"
            and not session.corrections_closed
            and session.replans < MAX_REPLANS
            and all(chosen.union(review.missing_ids).intersection(ids) for ids in analysis.support)
        )
        local = isinstance(model, Model) or getattr(model, "allow_reselection", False) is True
        enabled = local and os.getenv("ENABLE_LOCAL_RESELECTION") == "1"
        if not eligible or not enabled:
            session.record_review(
                operation, review, eligible=eligible, reason="disabled" if eligible else "stop"
            )
            return None, []
        session.checkpoint(guard)
        session.replans += 1
        session.record_review(operation, review, action="reselect", eligible=True)
        payload["review"] = review.feedback()
        payload["can_replan"] = False
        operation = "reselect"
