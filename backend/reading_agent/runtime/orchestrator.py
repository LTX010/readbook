"""The request lifecycle, bounded replanning loop and independent fallback."""

import asyncio

from ..contracts import QuestionRequest, QuestionTools, Rejected, ReviewResult, ToolAction
from ..evidence.coverage import review_candidates, verify_group
from ..evidence.verify import verify_selection
from ..guardrails.budget import MAX_REPLANS, REQUEST_SECONDS
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel
from ..memory.events import request as event_request
from ..memory.proof import enabled as memory_enabled
from ..observations import observer
from ..tasks.question import asks_for_future, direct_tools, route
from .fallback import MODEL_FAILURES, failure_code, restart_local, safety_failure
from .local import bind_anchor, review_anchor, run_local
from .planner import plan_step, position_lookup, understand
from .reflection import analyze, reflect, search_enabled
from .state import Session


def execute_once(session, action):
    """Reject a duplicate before lookup. Never turn it into a rule-based retry."""
    try:
        session.execute(action)
    except Rejected as exc:
        if str(exc) != "duplicate":
            raise
        return False
    return True


async def correct_lookup(session, model, guard, goal, source, *, rewrite_only=False):
    """One correction budget shared with reflection and local re-selection."""
    session.checkpoint(guard)
    missing = ReviewResult("missing_fact", source_ids=(source,) if source else ())
    eligible = bool(
        session.remaining and session.replans < MAX_REPLANS and not session.corrections_closed
    )
    if not eligible or not search_enabled():
        session.record_review(
            "search", missing, eligible=eligible, reason="disabled" if eligible else "budget"
        )
        return False
    session.record_review("search", missing, action="search", eligible=True)
    session.replans += 1
    session.coverage = ReviewResult("not_applicable")
    action = await plan_step(session, model, guard, goal, source=source, rewrite_only=rewrite_only)
    if action is None:
        reason = "finish"
    elif (rewrite_only and not action.query_terms) or not execute_once(session, action):
        reason = "duplicate"
    elif not session.observations[-1]["new_ids"]:
        reason = "no_new_evidence"
    else:
        return True
    session.record_review("search", missing, reason=reason)
    return False


async def run_autonomous(session, model: AutonomousModel, guard: ScopeGuard):
    session.checkpoint()
    await understand(session, model, guard)
    for goal in range(1, len(session.plan.goals) + 1):
        if not session.remaining:
            break
        session.checkpoint()
        action = await plan_step(session, model, guard, goal)
        if action is None:
            break
        if not execute_once(session, action):
            # No more actions after a duplicate, including corrections.
            session.corrections_closed = True
            session.record_review("plan", ReviewResult("not_applicable"), reason="duplicate")
            break
        if action.tool == "search" and not session.spans:
            # A rewrite stays on the same authorized question. It has no source ID.
            if not await correct_lookup(session, model, guard, goal, "", rewrite_only=True):
                return []
        elif not session.tools.term and not session.spans:
            break

    # A pending index or memory miss can still be reviewed at the original anchor.
    if not session.spans and not (
        session.tools.term
        and session.observations
        and session.observations[-1]["tool"] == "memory"
        and session.observations[-1].get("outcome") in {"not_ready", "miss", "not_applicable"}
    ):
        return []

    while True:
        analysis = await analyze(session, model, guard)
        retry, spans = await reflect(session, model, guard, analysis)
        if retry is None:
            return spans
        if not await correct_lookup(session, model, guard, retry.missing_goal, retry.source):
            return []


def model_citations(session, spans):
    """Only project an exact, explicitly selected proof. Never consult the rule engine."""
    if not spans:
        return []
    if not session.within_scope(spans, session.scope.cursor):
        session.record_review("final", ReviewResult("safety_block"), reason="invalid_source")
        return []
    for group in session.coverage.groups:
        required = [session.spans[eid] for eid in group.required_ids]
        if len(spans) == len(required) and set(spans) == set(required):
            position = position_lookup(session.question, session.tools.term)
            if position and not any(
                step["tool"] == position
                and not step["source"]
                and tuple(step["ids"]) == group.display_ids
                for step in session.observations
            ):
                session.record_review(
                    "final", ReviewResult("safety_block"), reason="invalid_source"
                )
                return []
            return session.select(group.display_ids)
    return []


def run_rules(session, intent):
    if intent != "abstain" and session.tools.term and memory_enabled():
        query = event_request(session.question, session.tools.term)
        if query and query.term == session.tools.term:
            session.execute(ToolAction(tool="memory"))
            proof = session.event_proof
            if proof is not None and proof.outcome not in {"not_ready", "not_applicable"}:
                review = session.coverage = review_candidates(session)
                session.record_review("coverage", review)
                if review.code == "ready":
                    return session.select(review.groups[0].required_ids)
                if review.code != "not_applicable":
                    return []
    return run_local(session, intent)


def local_request(tools, request):
    initial = intent = route(request.question)
    if not asks_for_future(request.question):
        event = event_request(request.question, tools.term)
        if event and (event.by_item or memory_enabled()):
            if request.selection is None or (event.by_item and tools.term in event.term):
                tools = bind_anchor(tools, event.term)
            if event.by_item or (tools.term and tools.term == event.term):
                return tools, "search", initial
        anchor = review_anchor(request.question)
        if anchor:
            if request.selection is None:
                tools = bind_anchor(tools, anchor)
            return tools, "search", initial
    if request.selection is None and intent != "abstain":
        tools, intent = direct_tools(tools, request.question, intent)
    return tools, intent, initial


async def run_question(
    request: QuestionRequest,
    tools: QuestionTools,
    guard: ScopeGuard,
    model: AutonomousModel | None,
    *,
    timeout: float,
):
    question = request.question
    ready = model is not None and bool(model.ready)
    use_model = ready and bool(tools.prefix.text) and not asks_for_future(question)
    if use_model:
        initial, intent = "workflow", None
    else:
        tools, intent, initial = local_request(tools, request)
    trace = observer.get()
    if trace:
        trace.route(initial, intent, ready)
    session = Session(tools, question)
    engine, fallback = "rules", None
    if use_model:
        if trace:
            trace.begin("model")
        try:
            if not isinstance(model, AutonomousModel):
                raise Rejected("invalid_response")
            with guard.activate():
                # Queueing, planning and any correction share the same deadline.
                budget = min(timeout, REQUEST_SECONDS)
                session.deadline = session.started + budget
                async with asyncio.timeout(budget):
                    spans = await run_autonomous(session, model, guard)
                    session.checkpoint()
                    intent = session.plan.intent
            engine = "model"
        except MODEL_FAILURES as exc:
            guard.recheck()
            reason = safety_failure(exc)
            if not session.within_scope(session.spans.values(), guard.snapshot.cursor):
                reason = "invalid_source"
            if reason:
                session.record_review("final", ReviewResult("safety_block"), reason=reason)
                engine, intent, spans = (
                    "model",
                    session.plan.intent if session.plan else "abstain",
                    [],
                )
            else:
                fallback = failure_code(exc)
                tools, intent, _ = local_request(tools, request)
                session = restart_local(tools, question, fallback)
    if engine == "rules":
        if trace:
            trace.begin("rules")
        with guard.activate():
            guard.recheck()
            spans = run_rules(session, intent)
    if trace:
        trace.stage("initial", tuple(spans))
    guard.recheck()
    if engine == "model":
        if session.incomplete_context:
            session.record_review("final", ReviewResult("incomplete_context"))
        verified = model_citations(session, spans)
    elif session.coverage.code != "not_applicable":
        verified = verify_group(session, spans) if spans else []
    else:
        verified = verify_selection(session, spans, intent=intent, direct=request.selection is None)
    if trace:
        trace.stage("verify_selection", tuple(verified))
    if not session.within_scope(verified, guard.snapshot.cursor):
        verified = []
    if spans:
        session.record_review("final", ReviewResult("verified" if verified else "unverified"))
    guard.recheck()
    items = session.tools.verify(verified)
    if trace:
        trace.stage("verify", tuple((item["start"], item["end"]) for item in items))
    guard.recheck()
    status = "INSUFFICIENT" if not items else ("EVIDENCE" if engine == "model" else "RAW_ONLY")
    return dict(
        **tools.prefix.scope.fields(),
        intent=intent,
        engine=engine,
        status=status,
        items=items,
        tools=tools.calls,
        steps=session.trace(),
        fallback=fallback,
    )
