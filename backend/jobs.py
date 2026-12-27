"""Durable queue consumers for local inference and offline rule extraction."""

import asyncio
import logging
import sqlite3

import httpx

from .reading_agent.guardrails.scope import ScopeGuard
from .reading_agent.llm.provider import Extractor
from .reading_agent.memory.extract import literal_links
from .text import Problem, Snapshot, sentences

log = logging.getLogger(__name__)


async def extract_job(store, job, model: Extractor | None):
    """Adapters see only this authorized block. Persist positions in book coordinates."""
    key, revision, start, end = job[:4]
    meta = store.meta(key, revision)
    if not 0 <= start < end <= meta["cursor"]:
        raise ValueError("invalid job range")
    block = store.index(key).text[start:end]
    if model is None:
        rows = literal_links(block, sentences(block, 0, len(block)))
    else:
        guard = ScopeGuard(Snapshot(key, revision, meta["cursor"]), store.meta)
        with guard.activate():
            rows = await model.extract(block, 0, len(block))
            guard.recheck()
    edges = []
    for subject, predicate, obj, a, b in rows:
        if not 0 <= a < b <= len(block):
            raise ValueError("invalid job evidence")
        edges.append((subject, predicate, obj, start + a, start + b))
    return edges


async def worker(store, model: Extractor | None = None):
    job = None
    while True:
        try:
            if job is not None:
                # A storage outage can also prevent the rollback cleanup.
                # Retain only this token until its guarded release succeeds.
                store.release(job)
                job = None
            if model and model.front:
                await asyncio.sleep(0.5)
                continue
            if not model or model.ready:
                job = store.claim()
            if job is None:
                rebuilt = store.backfill_events()
                await asyncio.sleep(0.01 if rebuilt else 0.5)
                continue
            try:
                edges = await extract_job(store, job, model)
            except Problem as exc:
                if exc.code not in {"SCOPE_CHANGED", "BOOK_NOT_FOUND"}:
                    raise
                # The progress transaction already replaced or removed this job.
                job = None
                continue
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                httpx.HTTPError,
                TimeoutError,
            ) as exc:
                log.warning("Background extraction failed (%s)", type(exc).__name__)
                edges = None
            store.finish(job, edges)
            job = None
            await asyncio.sleep(0.05 if model else 0.005)
        except (sqlite3.Error, ValueError) as exc:
            log.warning("Background storage failed (%s)", type(exc).__name__)
            await asyncio.sleep(0.5)
