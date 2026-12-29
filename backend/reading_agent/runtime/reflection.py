"""Review complete candidate groups and request at most one independent correction."""

import os
from copy import deepcopy

from ..contracts import EvidenceGroup, Rejected, ReviewResult
from ..evidence.positions import positions_match
from ..guardrails.budget import MAX_CITATIONS, MAX_REPLANS
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..llm.schemas import Analysis, Reflection
from ..llm.sglang import Model
from ..observations import observer
from .planner import task_payload


def review_selection(selected: set[str], groups: dict[str, EvidenceGroup]) -> ReviewResult:
    if not selected:
        return ReviewResult("abstain")
    if not groups:
        return ReviewResult("unverified")
    candidates = []
    for group in groups.values():
        required = group.required_ids
        if selected == set(required):
            return ReviewResult("complete")
        if selected < set(required):
            candidates.append(required)
    if len(candidates) != 1:
        return ReviewResult("unverified")
    return ReviewResult(
        "incomplete_selection",
        tuple(i for i in candidates[0] if i not in selected),
        allowed_actions=("reselect",),
    )


def search_enabled():
    return os.getenv("ENABLE_REVIEW_SEARCH") != "0"


def declared_groups(session, analysis: Analysis) -> tuple[EvidenceGroup, ...]:
    """Check the shape and membership of model-declared proofs, never their meaning."""
    context = set(analysis.context)
    if len(context) != len(analysis.context) or not context <= session.spans.keys():
        raise Rejected("invalid_selection")
    groups = []
    if analysis.alternatives and not all(analysis.support):
        raise Rejected("invalid_selection")
    for index, support in enumerate((analysis.support, *analysis.alternatives)):
        if len(support) != len(session.plan.goals):
            raise Rejected("invalid_selection")
        for ids in support:
            if len(ids) != len(set(ids)) or not set(ids) <= session.spans.keys():
                raise Rejected("invalid_selection")
        required = set().union(*support)
        if not context <= required:
            raise Rejected("invalid_selection")
        if not all(support):
            if index:
                raise Rejected("invalid_selection")
            continue
        # Normalize IDs for presentation, without adding any omitted candidate.
        ordered = tuple(sorted(required, key=session.spans.get))
        group = EvidenceGroup(ordered, tuple(i for i in ordered if i in context))
        if group in groups or any(not set(row) - context for row in support):
            raise Rejected("invalid_selection")
        if not positions_match(session, support, group):
            session.record_review(
                "coverage", ReviewResult("unverified"), reason="position_mismatch"
            )
            continue
        if len(group.display_ids) <= MAX_CITATIONS:
            groups.append(group)
    return tuple(groups)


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
    groups = declared_groups(session, result)
    session.coverage = ReviewResult("ready" if groups else "missing_fact", groups=groups)
    session.record_review("coverage", session.coverage)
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
        trace.selection(
            tuple(i.id for i in decision.items),
            tuple((key, group.required_ids) for key, group in groups.items()),
        )
    return decision


async def reflect(session, model: AutonomousModel, guard: ScopeGuard, analysis: Analysis):
    """A re-selection replaces the first result. It never merges two partial answers."""
    payload, groups = session.selection_payload()
    can_replan = bool(
        not session.corrections_closed
        and session.remaining
        and session.replans < MAX_REPLANS
        and search_enabled()
        and (session.tools.term or session.spans)
    )
    payload.update(
        goals=list(session.plan.goals),
        positions=[p.model_dump() for p in session.plan.positions],
        intent=session.plan.intent,
        **analysis.model_dump(),
        can_replan=can_replan,
        can_select=bool(groups) and not session.incomplete_context,
    )
    operation = "reflect"
    while True:
        decision = await _decision(session, model, guard, payload, groups, operation)
        if decision.status in {"INSUFFICIENT", "CONFLICT"}:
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
        if not groups or session.incomplete_context:
            code = "incomplete_context" if session.incomplete_context else "unverified"
            session.record_review(operation, ReviewResult(code), reason="goal_support")
            return None, []
        review = review_selection(chosen, groups)
        if review.code == "complete":
            return None, spans
        eligible = (
            review.code == "incomplete_selection"
            and not session.corrections_closed
            and session.replans < MAX_REPLANS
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
