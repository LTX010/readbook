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
from ..observations import observer
from .prompts import ASK, EXTRACT, PLAN
from .prompts.workflow import ACT, ANALYZE, MEMORY_ACT, POSITION_EVIDENCE, REFLECT, UNDERSTAND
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
        trace = (
            observer.get()
            if schema in (Action, Answer, TaskPlan, ToolAction, Analysis, Reflection)
            else None
        )
        if trace:
            trace.dispatch()
        try:
            response = await self.client.post("chat/completions", json=body)
        except httpx.TransportError:
            # Stop starting new requests until the monitor sees the service again.
            self.ready = False
            raise
        if trace:
            trace.response(
                response.extensions.get("network_stream") is not None, response.status_code
            )
        if response.is_server_error:
            self.ready = False
        payload = response.raise_for_status().json()
        if trace:
            usage = payload.get("usage") if isinstance(payload, dict) else None
            count = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(count) is int and count >= 0:
                trace.usage(count)
        output = payload["choices"][0]["message"]["content"]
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
        prompt = UNDERSTAND
        if "previous" in data.get("tools", ()):
            prompt += "\n查找锚点上一次提及的位置用 previous，只需一个查找目标。"
        return await self.foreground(TaskPlan, prompt, data, 240)

    async def act(self, data):
        # The capability comes from the authorized question and tool list, never an index probe.
        prefer_memory = data.get("memory_capability") and not data["observations"]
        return await self.foreground(ToolAction, MEMORY_ACT if prefer_memory else ACT, data, 96)

    async def analyze(self, data):
        return await self.foreground(Analysis, position_prompt(ANALYZE, data), data, 192)

    async def reflect(self, data):
        return await self.foreground(Reflection, position_prompt(REFLECT, data), data, 192)


def position_prompt(prompt, data):
    if any(step["tool"] == "previous" and step["ids"] for step in data.get("observations", ())):
        return prompt + POSITION_EVIDENCE
    return prompt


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
