"""Public inference imports and the application's readiness monitor."""

import asyncio

from .reading_agent.contracts import Action, Strict
from .reading_agent.llm.prompts import ASK, EXTRACT, PLAN
from .reading_agent.llm.schemas import Answer, Choice, Link, Links
from .reading_agent.llm.sglang import Model, extract, quotes

__all__ = [
    "ASK",
    "EXTRACT",
    "PLAN",
    "Action",
    "Answer",
    "Choice",
    "Link",
    "Links",
    "Model",
    "Strict",
    "extract",
    "quotes",
]

PROBE_INTERVAL = 10


async def monitor(model):
    while True:
        await model.probe()
        await asyncio.sleep(PROBE_INTERVAL)
