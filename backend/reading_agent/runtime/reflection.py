"""Review complete candidate groups and request at most one independent correction."""

from copy import deepcopy

from pydantic import ValidationError

from ..contracts import EvidenceGroup, Rejected, ReviewResult
from ..evidence.declarations import DeclarationError, review_declaration
from ..guardrails.scope import ScopeGuard
from ..llm.external import ExternalModel
from ..llm.provider import AutonomousModel
from ..llm.schemas import Analysis, Reflection, validate_response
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


def _local(model, capability):
    # A controlled local adapter may explicitly implement one of the two
    # correction paths. Never add a request to the external transport.
    return not isinstance(model, ExternalModel) and (
        isinstance(model, Model) or getattr(model, capability, False) is True
    )


async def analyze(session, model: AutonomousModel, guard: ScopeGuard) -> Analysis:
    """Ask for a fresh declaration on a frozen pool, at most once on a safe duplicate."""
    session.checkpoint(guard)
    original = task_payload(session)
    feedback = None
    while True:
        payload = deepcopy(original)
        if feedback:
            payload["analysis_feedback"] = feedback
        session.checkpoint(guard)
        session.tools.calls.append("analyze")
        if trace := observer.get():
            trace.call("analyze")
        try:
            raw = await model.analyze(payload)
            session.checkpoint(guard)
            if task_payload(session) != original:
                raise Rejected("invalid_source")
            result = validate_response(Analysis, raw, original)
        except ValidationError:
            if feedback:
                session.record_review(
                    "analysis_repair", ReviewResult("unverified"), reason="malformed_analysis"
                )
                raise Rejected("invalid_selection") from None
            raise
        if trace:
            trace.validated("support")
        try:
            review = review_declaration(session, result)
        except DeclarationError as exc:
            eligible = exc.code in {"duplicate_id", "duplicate_group"} and session.can_correct
            retry = (
                eligible
                and session.corrections.analysis_repair
                and _local(model, "allow_analysis_repair")
            )
            session.record_review(
                "analysis_repair" if feedback else "analysis",
                ReviewResult("unverified"),
                action="analysis_repair" if retry else "",
                eligible=eligible,
                reason=exc.code,
                goal=exc.goal,
            )
            if not retry:
                raise
            session.spend_correction(guard)
            feedback = {
                "stage": "analyze",
                "code": exc.code,
                "allowed_actions": ["resubmit_analysis"],
            }
            if exc.goal is not None:
                feedback["goal"] = exc.goal
            continue
        session.coverage = review
        if feedback:
            session.record_review("analysis_repair", session.coverage, reason="resubmitted")
        session.record_review("coverage", session.coverage)
        return result


async def _decision(session, model, guard, data, groups, operation):
    session.checkpoint(guard)
    session.tools.calls.append(operation)
    if trace := observer.get():
        trace.call(operation)
    raw = await model.reflect(deepcopy(data))
    session.checkpoint(guard)
    decision = validate_response(Reflection, raw, data)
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
        session.can_correct
        and session.remaining
        and session.corrections.review_search
        and (session.tools.term or session.spans)
    )
    payload.update(
        goals=list(session.plan.goals),
        positions=[p.model_dump() for p in session.plan.positions],
        intent=session.plan.intent,
        **analysis.model_dump(),
        can_replan=can_replan,
        can_revise_plan=bool(
            session.can_correct
            and session.corrections.plan_revision
            and session.corrections.replan_feedback
            and session.spans
            and not groups
            and not session.incomplete_context
        ),
        request_gap=session.corrections.replan_feedback,
        can_select=bool(groups) and not session.incomplete_context,
    )
    operation = "reflect"
    while True:
        decision = await _decision(session, model, guard, payload, groups, operation)
        if decision.status in {"INSUFFICIENT", "CONFLICT"}:
            code = "abstain" if decision.status == "INSUFFICIENT" else "conflict"
            session.record_review(operation, ReviewResult(code))
            return None, []
        if decision.status == "REVISE_PLAN":
            if not payload["can_revise_plan"] or decision.missing_goal > len(analysis.support):
                raise Rejected("invalid_selection")
            return decision, []
        if decision.status == "REPLAN":
            if (
                decision.items
                or not decision.missing_goal
                or decision.missing_goal > len(analysis.support)
            ):
                raise Rejected("invalid_selection")
            if decision.source and decision.source not in session.spans:
                raise Rejected("invalid_action")
            if not decision.source and not session.tools.term:
                raise Rejected("invalid_action")
            if not payload["can_replan"]:
                reason = "budget" if session.corrections.review_search else "disabled"
                session.record_review(
                    operation,
                    ReviewResult("missing_fact"),
                    reason=reason,
                    goal=decision.missing_goal,
                )
                return None, []
            if bool(decision.gap) != payload["request_gap"]:
                raise Rejected("invalid_selection")
            return decision, []
        if decision.source or decision.missing_goal is not None or not decision.items:
            raise Rejected("invalid_selection")
        session.tools.calls.append("select")
        spans, chosen = session.expand_selection([item.id for item in decision.items], groups)
        if session.incomplete_context:
            return None, []
        if not groups:
            session.record_review(operation, ReviewResult("unverified"), reason="goal_support")
            return None, []
        review = review_selection(chosen, groups)
        if review.code == "complete":
            return None, spans
        eligible = review.code == "incomplete_selection" and session.can_correct
        enabled = _local(model, "allow_reselection") and session.corrections.local_reselection
        if not eligible or not enabled:
            session.record_review(
                operation, review, eligible=eligible, reason="disabled" if eligible else "stop"
            )
            return None, []
        session.spend_correction(guard)
        session.record_review(operation, review, action="reselect", eligible=True)
        payload["review"] = review.feedback()
        payload["can_replan"] = False
        payload["can_revise_plan"] = False
        operation = "reselect"
