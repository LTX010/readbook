"""The request lifecycle, bounded replanning loop and independent fallback."""

import asyncio

from ..contracts import QuestionRequest, QuestionTools, Rejected, ReviewResult, ToolAction
from ..evidence.coverage import review_candidates, verify_group
from ..evidence.verify import verify_selection
from ..guardrails.budget import MAX_REPLANS, REQUEST_SECONDS
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel, Planner, Selector
from ..memory.events import request as event_request
from ..memory.proof import enabled as memory_enabled
from ..observations import observer
from ..tasks.question import asks_for_future, direct_tools, needs_planning, route
from .fallback import MODEL_FAILURES, failure_code, restart_local
from .legacy import run_legacy
from .local import bind_anchor, review_anchor, run_local
from .planner import plan_step, understand
from .reflection import analyze, reflect, review_search, search_enabled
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
            # Stop retrieval. A complete, independently verified candidate group
            # may still go to its first model selection under the same deadline.
            review = review_candidates(session)
            session.record_review("plan", review, reason="duplicate")
            if review.code == "ready":
                session.corrections_closed = True
                break
            return []
        if session.observations[-1].get("outcome") == "conflict":
            session.record_review("coverage", ReviewResult("conflict"))
            return []
        if not session.tools.term and not session.spans:
            # The only permitted unbound lookup has already run.
            break

    while session.observations:
        session.checkpoint()
        review = session.coverage = review_candidates(session)
        if review.code == "missing_fact":
            eligible = bool(
                session.remaining
                and review.source_ids
                and session.replans < MAX_REPLANS
                and "search" in review.allowed_actions
            )
            if not eligible or not search_enabled():
                session.record_review(
                    "coverage",
                    review,
                    eligible=eligible,
                    reason="disabled" if eligible else "budget",
                )
                return []
            session.replans += 1
            session.record_review("coverage", review, action="search", eligible=True)
            action = await review_search(session, model, guard)
        else:
            if review.code not in {"ready", "not_applicable"}:
                session.record_review("coverage", review, reason=review.code)
                return []
            session.record_review("coverage", review)
            analysis = await analyze(session, model, guard)
            retry, spans = await reflect(session, model, guard, analysis)
            if retry is None:
                return spans
            session.checkpoint()
            session.replans += 1
            action = await plan_step(session, model, guard, retry.missing_goal, source=retry.source)
        before = len(session.spans)
        if action is None:
            reason = "finish"
        elif not execute_once(session, action):
            reason = "duplicate"
        elif len(session.spans) == before:
            reason = "no_new_evidence"
        else:
            continue
        session.record_review("search", review, reason=reason)
        return []
    return []


def run_rules(session, intent):
    if session.v2 and intent != "abstain" and session.tools.term and memory_enabled():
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


def local_request(tools, request, autonomous):
    initial = intent = route(request.question)
    if autonomous and not asks_for_future(request.question):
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
        tools, intent = direct_tools(tools, request.question, intent, v2=autonomous)
    return tools, intent, initial


async def run_question(
    request: QuestionRequest,
    tools: QuestionTools,
    guard: ScopeGuard,
    model: Selector | Planner | AutonomousModel | None,
    *,
    timeout: float,
    autonomous: bool = False,
):
    question = request.question
    ready = bool(
        model is not None and model.ready and (autonomous or isinstance(model, (Planner, Selector)))
    )
    use_workflow = (
        autonomous and ready and bool(tools.prefix.text) and not asks_for_future(question)
    )
    if use_workflow:
        # Do not let a legacy routing miss veto an otherwise valid question.
        initial, intent = "workflow", None
    else:
        tools, intent, initial = local_request(tools, request, autonomous)
    trace = observer.get()
    if trace:
        trace.route(initial, intent, ready, autonomous)
    session = Session(tools, question)
    session.v2 = autonomous
    engine, fallback = "rules", None
    if ready and (use_workflow or (not autonomous and needs_planning(intent, question))):
        if trace:
            trace.begin("model")
        try:
            with guard.activate():
                # All waits and the optional replan share one request deadline.
                async with asyncio.timeout(min(timeout, REQUEST_SECONDS)):
                    if use_workflow:
                        session.deadline = session.started + min(timeout, REQUEST_SECONDS)
                        spans = await run_autonomous(session, model, guard)
                        session.checkpoint()
                        intent = session.plan.intent
                    else:
                        spans = await run_legacy(session, model, guard)
            engine = "model"
        except MODEL_FAILURES as exc:
            fallback = failure_code(exc)
    if fallback:
        guard.recheck()
        if use_workflow:
            tools, intent, _ = local_request(tools, request, autonomous)
        session = restart_local(tools, question, fallback)
        session.v2 = autonomous
    if engine == "rules":
        if trace:
            trace.begin("rules")
        with guard.activate():
            guard.recheck()
            spans = run_rules(session, intent)
    if trace:
        trace.stage("initial", tuple(spans))
    # The model cannot opt out of server-side checks by naming another intent.
    guard.recheck()
    check_intent = route(question) if session.plan else intent
    if autonomous and session.coverage.code != "not_applicable":
        verified = verify_group(session, spans) if spans else []
    else:
        verified = verify_selection(
            session, spans, engine=engine, intent=check_intent, direct=request.selection is None
        )
        if session.plan and set(verified) != set(spans):
            verified = []
    if trace:
        trace.stage("verify_selection", tuple(verified))
    if not session.within_scope(verified, guard.snapshot.cursor):
        verified = []
    if autonomous and spans:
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
