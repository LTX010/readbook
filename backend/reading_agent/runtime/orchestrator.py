"""Enforce one deadline, a clean fallback and a final scope check."""

import asyncio

from ..contracts import QuestionRequest, QuestionTools
from ..evidence.verify import verify_selection
from ..guardrails.scope import ScopeGuard
from ..llm.provider import Selector
from ..tasks.question import direct_tools, needs_planning, route
from .fallback import MODEL_FAILURES, failure_code, restart_local
from .local import run_local
from .planner import run_model
from .state import Session


async def run_question(
    request: QuestionRequest,
    tools: QuestionTools,
    guard: ScopeGuard,
    model: Selector | None,
    *,
    timeout: float,
):
    selection, question = request.selection, request.question
    intent = route(question)
    if selection is None and intent != "abstain":
        tools, intent = direct_tools(tools, question, intent)
    session = Session(tools, question)
    engine = "rules"
    fallback = None
    if model and model.ready and needs_planning(intent, question):
        try:
            # Queue wait, all decisions and final selection share one deadline.
            async with asyncio.timeout(timeout):
                spans = await run_model(session, model, guard)
            engine = "model"
        except MODEL_FAILURES as exc:
            fallback = failure_code(exc)
    if fallback:
        guard.recheck()
        session = restart_local(tools, question, fallback)
    if engine == "rules":
        spans = run_local(session, intent)
    spans = verify_selection(session, spans, engine=engine, intent=intent, direct=selection is None)
    items = tools.verify(spans)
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
