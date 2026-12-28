"""Opt-in, foreground-only Chat Completions adapter for the reading agent."""

import asyncio
import json
import os
import tomllib
from pathlib import Path

import httpx

from ..guardrails.scope import check_before_send
from .provider import WorkflowModel
from .schemas import message_data, output_schema


def load_external_model(path: Path):
    # Never send a key from one configuration to an endpoint from another.
    fields = ("base_url", "api_key", "model")
    config = {field: os.getenv("LLM_" + field.upper()) for field in fields}
    if not any(value is not None for value in config.values()):
        try:
            config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            raise ValueError("Cannot read llm.local.toml or parse it as UTF-8 TOML") from None
    if set(config) != set(fields):
        raise ValueError("Expected only base_url, api_key and model in llm.local.toml")
    return ExternalModel(**config)


class ExternalModel(WorkflowModel):
    """No background extraction or discovery requests to an external provider."""

    def __init__(self, *, base_url: str, api_key: str, model: str):
        for field, value in (("base_url", base_url), ("api_key", api_key), ("model", model)):
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"Missing or invalid external model setting: {field}")
        if not api_key.isascii() or not api_key.isprintable() or " " in api_key:
            raise ValueError("Invalid external model api_key")
        try:
            url = httpx.URL(base_url)
        except (httpx.InvalidURL, ValueError):
            raise ValueError("Invalid external model base_url") from None
        local_http = url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.host
            or (url.scheme != "https" and not local_http)
            or url.userinfo
            or "?" in base_url
            or "#" in base_url
            or any(c.isspace() for c in base_url)
        ):
            raise ValueError("Use an HTTPS base_url without credentials, query or fragment")
        self.name = model
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            trust_env=False,
            follow_redirects=False,
            timeout=12,
        )
        self.slots = asyncio.Semaphore(2)
        # Some providers have no /models route. Availability is tested on each question.
        self.ready = True

    async def close(self):
        await self.client.aclose()

    async def foreground(self, schema, prompt, data, tokens):
        # JSON mode has wider support than provider-specific constrained decoding.
        # The server still validates both the shape and the actual tool/evidence IDs.
        instructions = (
            prompt
            + "\n只返回符合以下 JSON Schema 的 JSON 对象。\n"
            + json.dumps(output_schema(schema, data), ensure_ascii=False)
        )
        body = {
            "model": self.name,
            "stream": False,
            "max_tokens": tokens,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": instructions},
                {
                    "role": "user",
                    "content": json.dumps(message_data(schema, data), ensure_ascii=False),
                },
            ],
            "response_format": {"type": "json_object"},
        }
        async with self.slots:
            check_before_send()
            response = await self.client.post("chat/completions", json=body)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return schema.model_validate_json(content)
