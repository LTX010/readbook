"""Local-only SGLang adapter. Neither prose nor reasoning from the model is rendered."""

import asyncio
import json
import os
from urllib.parse import urlsplit

import httpx

from ...text import sentences
from ..contracts import Action, ToolAction
from ..guardrails.scope import check_before_send
from ..memory.extract import valid_relation
from .prompts import ASK, EXTRACT, PLAN
from .prompts.workflow import ACT, ANALYZE, REFLECT, UNDERSTAND
from .schemas import Analysis, Answer, Links, Reflection, TaskPlan, output_schema


class Model:
    def __init__(self):
        base = os.getenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1").rstrip("/")
        url = urlsplit(base)
        if (
            url.scheme not in {"http", "https"}
            or url.hostname not in {"localhost", "127.0.0.1", "::1"}
            or url.username
        ):
            raise ValueError("SGLANG_BASE_URL must point to loopback")
        self.client = httpx.AsyncClient(base_url=base + "/", trust_env=False, timeout=12)
        self.name = os.getenv("MODEL_NAME", "")
        # None until the first probe completes. Both None and False use local lookup.
        self.ready: bool | None = None
        self.front = 0
        self.slots = asyncio.Semaphore(2)

    async def extract(self, text, start, end):
        return await extract(self, text, start, end)

    async def probe(self):
        try:
            result = await self.client.get("models", timeout=1.5)
            models = [m["id"] for m in result.raise_for_status().json()["data"]]
            if not self.name:
                self.name = models[0]
            self.ready = self.name in models
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            self.ready = False

    async def close(self):
        await self.client.aclose()

    async def request(self, schema, prompt, data, tokens):
        body = {
            "model": self.name,
            "temperature": 0,
            "stream": False,
            "max_tokens": tokens,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": output_schema(schema, data)},
            },
        }
        try:
            response = await self.client.post("chat/completions", json=body)
        except httpx.TransportError:
            # Stop starting new requests until the monitor sees the service again.
            self.ready = False
            raise
        if response.is_server_error:
            self.ready = False
        output = response.raise_for_status().json()["choices"][0]["message"]["content"]
        return schema.model_validate_json(output)

    async def foreground(self, schema, prompt, data, tokens):
        self.front += 1
        try:
            async with asyncio.timeout(12), self.slots:
                check_before_send()
                return await self.request(schema, prompt, data, tokens)
        finally:
            self.front -= 1

    async def plan(self, data):
        return await self.foreground(Action, PLAN, data, 96)

    async def choose(self, data):
        return await self.foreground(Answer, ASK, data, 192)

    async def understand(self, data):
        return await self.foreground(TaskPlan, UNDERSTAND, data, 240)

    async def act(self, data):
        return await self.foreground(ToolAction, ACT, data, 96)

    async def analyze(self, data):
        return await self.foreground(Analysis, ANALYZE, data, 192)

    async def reflect(self, data):
        return await self.foreground(Reflection, REFLECT, data, 192)


def quotes(text, spans):
    return {f"E{i}": text[a:b] for i, (a, b) in enumerate(spans, 1)}


async def extract(model, text, start, end):
    spans = sentences(text, start, end)
    if not spans:
        return []
    links = []
    for pos in range(0, len(spans), 32):
        batch = spans[pos : pos + 32]
        data = quotes(text, batch)
        lookup = dict(zip(data, batch))
        check_before_send()
        result = await model.request(Links, EXTRACT, data, 512)
        for edge in result.items:
            if edge.id not in data:
                raise ValueError("unknown evidence")
            if valid_relation(data[edge.id], edge.subject, edge.predicate, edge.object):
                links.append((edge.subject, edge.predicate, edge.object, *lookup[edge.id]))
    return links
