"""Opt-in image generation. Only allow-listed visual details leave the reader."""

import asyncio
import base64
import binascii
import json
import os
from collections import OrderedDict
from secrets import token_urlsafe
from weakref import WeakValueDictionary

import httpx

from .text import Problem

MAX_IMAGE = 8 * 1024 * 1024
STYLE = "单人全身立绘，衣着完整，细腻手绘插画，简洁浅色背景，无文字，无其他人物。外观依据："


def configured_service():
    base = os.getenv("PORTRAIT_BASE_URL", "")
    model = os.getenv("PORTRAIT_MODEL", "")
    token = os.getenv("PORTRAIT_API_KEY", "")
    if not base and not model and not token:
        return None
    try:
        url = httpx.URL(base)
        local = url.host in {"127.0.0.1", "::1", "localhost"}
        if (
            not url.host
            or not model.strip()
            or url.userinfo
            or "?" in base
            or "#" in base
            or (url.scheme != "https" and not (local and url.scheme == "http"))
            or (not local and not token)
            or not token.isascii()
            or any(c.isspace() or not c.isprintable() for c in token + base)
        ):
            raise ValueError
    except (httpx.InvalidURL, ValueError):
        # Bad optional configuration must not prevent opening the library.
        return None
    return ImageService(url, model, token, local)


class ImageService:
    def __init__(self, url, model, token, local):
        self.url = url
        self.model = model
        self.token = token
        self.mode = "local" if local else "external"

    async def generate(self, prompt):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        async with (
            httpx.AsyncClient(
                base_url=self.url,
                headers=headers,
                trust_env=False,
                follow_redirects=False,
                timeout=90,
            ) as client,
            client.stream(
                "POST", "images/generations", json={"model": self.model, "prompt": prompt, "n": 1}
            ) as response,
        ):
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_IMAGE * 3 // 2:
                    raise ValueError
        # Never follow a provider-supplied URL or embed markup.
        data = json.loads(raw)["data"][0]["b64_json"]
        image = base64.b64decode(data, validate=True)
        if len(image) > MAX_IMAGE:
            raise ValueError
        if image.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "png"
        elif image.startswith(b"\xff\xd8\xff"):
            mime = "jpeg"
        elif image.startswith(b"RIFF") and image[8:12] == b"WEBP":
            mime = "webp"
        else:
            raise ValueError
        return f"data:image/{mime};base64,{data}"


class Portraits:
    def __init__(self, store, service):
        self.store = store
        self.service = service
        self.mode = service.mode if service else "disabled"
        self.locks = WeakValueDictionary()
        self.cards = OrderedDict()

    def remember(self, binding, card):
        """Keep exactly the reviewed evidence for a click, without re-running a paid model."""
        ref = token_urlsafe(18)
        self.cards[ref] = (binding, card)
        if len(self.cards) > 32:
            self.cards.popitem(last=False)
        return ref

    def reviewed(self, binding, ref):
        saved = self.cards.get(ref)
        if not saved or saved[0] != binding:
            raise Problem("PROFILE_EXPIRED", 422)
        return saved[1]

    def forget(self, key):
        for ref, (binding, _) in list(self.cards.items()):
            if binding[0].book_id == key:
                del self.cards[ref]

    async def resolve(self, scope, card, candidate, generate=False):
        details = card["appearance"]
        if not details:
            if generate:
                raise Problem("NO_APPEARANCE", 422)
            return None

        subject = json.dumps([card["name"], candidate], ensure_ascii=False)
        prompt = STYLE + "、".join(item["value"] for item in details)
        # The identity revelation may be later than the description itself.
        end = max(max(item["source"]["end"], item.get("via", {}).get("end", 0)) for item in details)
        key = (scope.book_id, subject)

        def cached():
            self.store.meta(scope.book_id, scope.revision)
            return self.store.portrait(scope, subject, prompt)

        image = cached()
        if image or not generate:
            return image
        if not self.service:
            raise Problem("PORTRAIT_DISABLED", 503)

        # Concurrent tabs can request the same portrait. Recheck the cache after waiting.
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            if image := cached():
                return image
            try:
                async with asyncio.timeout(95):
                    image = await self.service.generate(prompt)
            except (
                TimeoutError,
                httpx.HTTPError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                binascii.Error,
            ):
                raise Problem("PORTRAIT_FAILED", 502) from None
            self.store.save_portrait(scope, subject, prompt, end, image)
            return image
