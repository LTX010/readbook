"""Durable queue consumers. Default operation requires no inference runtime."""

import asyncio
import logging

import httpx

from .reading_agent.llm.provider import Extractor
from .reading_agent.memory.extract import literal_links
from .text import sentences

log = logging.getLogger(__name__)


async def worker(store, model: Extractor | None = None):
    while True:
        if (model and (not model.ready or model.front)) or not (job := store.claim()):
            await asyncio.sleep(0.5)
            continue
        key, _revision, a, b = job
        text = store.index(key).text
        try:
            if model:
                edges = await model.extract(text, a, b)
            else:
                edges = list(literal_links(text, sentences(text, a, b)))
        except (ValueError, TypeError, KeyError, IndexError, httpx.HTTPError, TimeoutError) as exc:
            log.warning("Background extraction failed (%s)", type(exc).__name__)
            edges = None
        store.finish(job, edges)
        del text
        await asyncio.sleep(0.05 if model else 0.005)
