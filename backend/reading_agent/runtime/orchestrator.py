"""Enforce one deadline, a clean fallback and a final scope check."""

import asyncio
import logging

import httpx

from ...text import Problem
from ..contracts import Rejected
from ..evidence.verify import verify_selection
from ..tasks.question import direct_tools, needs_planning, route
from .local import run_local
from .planner import run_model
from .state import Session

LOG = logging.getLogger(__name__)


async def run_question(agent, key, revision, selection, question, *, timeout):
    if not question.strip() or len(question) > 200:
        raise Problem()
    tools = agent.tools(key, revision, selection)
    intent = route(question)
    if selection is None and intent != "abstain":
        tools, intent = direct_tools(tools, question, intent)
    session = Session(tools, question)
    engine = "rules"
    fallback = None
    if agent.model and agent.model.ready and needs_planning(intent, question):
        try:
            # Queue wait, all decisions and final selection share one deadline.
            async with asyncio.timeout(timeout):
                spans = await run_model(session, agent.model, agent.store.meta)
            engine = "model"
        except Rejected as exc:
            fallback = str(exc)
        except (TimeoutError, httpx.TimeoutException):
            fallback = "timeout"
        except httpx.HTTPError:
            fallback = "unavailable"
        except (ValueError, KeyError, IndexError, TypeError):
            fallback = "invalid_response"
    if fallback:
        agent.store.meta(key, revision)
        LOG.warning("Agent switched to local tools (%s)", fallback)
        tools.calls.append("fallback")
        # Never let a rejected plan influence the offline evidence pool.
        session = Session(tools, question)
    if engine == "rules":
        spans = run_local(session, intent)
    spans = verify_selection(session, spans, engine=engine, intent=intent, direct=selection is None)
    items = tools.verify(spans)
    agent.store.meta(key, revision)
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
