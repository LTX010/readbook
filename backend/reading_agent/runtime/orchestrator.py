"""The request lifecycle, bounded replanning loop and independent fallback."""

import asyncio

from ..contracts import QuestionRequest, QuestionTools, Rejected
from ..evidence.verify import verify_selection
from ..guardrails.scope import ScopeGuard
from ..llm.provider import AutonomousModel, Planner, Selector
from ..tasks.question import asks_for_future, direct_tools, needs_planning, route
from .fallback import MODEL_FAILURES, failure_code, restart_local
from .legacy import run_legacy
from .local import run_local
from .planner import plan_step, understand
from .reflection import analyze, reflect
from .state import Session


def execute_once(session, action):
    """A duplicate ends the attempt without a weaker rule-based retry."""
    try:
        session.execute(action)
    except Rejected as exc:
        if str(exc) != "duplicate":
            raise
        return False
    return True


async def run_autonomous(session, model: AutonomousModel, guard: ScopeGuard):
    await understand(session, model, guard)
    for goal in range(1, len(session.plan.goals) + 1):
        if not session.remaining:
            break
        action = await plan_step(session, model, guard, goal)
        if action is None:
            break
        if not execute_once(session, action):
            return []
        if not session.tools.term and not session.spans:
            # The only permitted unbound lookup has already run.
            break

    while session.observations:
        analysis = await analyze(session, model, guard)
        retry, spans = await reflect(session, model, guard, analysis)
        if retry is None:
            return spans
        session.replans += 1
        action = await plan_step(session, model, guard, retry.missing_goal, source=retry.source)
        before = len(session.spans)
        if action is None or not execute_once(session, action) or len(session.spans) == before:
            return []
    return []


def local_request(tools, request):
    intent = route(request.question)
    if request.selection is None and intent != "abstain":
        tools, intent = direct_tools(tools, request.question, intent)
    return tools, intent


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
        intent = None
    else:
        tools, intent = local_request(tools, request)
    session = Session(tools, question)
    engine, fallback = "rules", None
    if ready and (use_workflow or (not autonomous and needs_planning(intent, question))):
        try:
            with guard.activate():
                # All waits and the optional replan share one request deadline.
                async with asyncio.timeout(timeout):
                    if use_workflow:
                        spans = await run_autonomous(session, model, guard)
                        intent = session.plan.intent
                    else:
                        spans = await run_legacy(session, model, guard)
            engine = "model"
        except MODEL_FAILURES as exc:
            fallback = failure_code(exc)
    if fallback:
        guard.recheck()
        if use_workflow:
            tools, intent = local_request(tools, request)
        session = restart_local(tools, question, fallback)
    if engine == "rules":
        spans = run_local(session, intent)
    # The model cannot opt out of server-side checks by naming another intent.
    guard.recheck()
    check_intent = route(question) if session.plan else intent
    verified = verify_selection(
        session, spans, engine=engine, intent=check_intent, direct=request.selection is None
    )
    if session.plan and set(verified) != set(spans):
        verified = []
    if not session.within_scope(verified, guard.snapshot.cursor):
        verified = []
    items = session.tools.verify(verified)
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
