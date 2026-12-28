"""On-demand, local-only portrait generation, outside the model tool registry."""

import asyncio
import base64
import hashlib
import json
import struct
import time
import zlib
from dataclasses import dataclass
from secrets import token_urlsafe
from typing import Protocol

import httpx

from .reading_agent.contracts import EvidenceSpan
from .text import Prefix, Problem, Snapshot


@dataclass(frozen=True)
class PortraitSource:
    scope: Snapshot
    person: EvidenceSpan
    descriptions: tuple[EvidenceSpan, ...]
    max_input_end: int

    def excerpts(self, prefix: Prefix) -> tuple[str, ...]:
        """Re-read approved description spans after the caller refreshes scope."""
        if prefix.scope != self.scope:
            raise Problem("SCOPE_CHANGED", 409)
        if not self.descriptions or not 0 < self.max_input_end <= self.scope.cursor:
            raise Problem()
        for a, b in (self.person, *self.descriptions):
            if not 0 <= a < b <= self.max_input_end:
                raise Problem()
        return tuple(prefix.text[a:b] for a, b in self.descriptions)


class PortraitProvider(Protocol):
    """Trusted local adapter. Change version whenever service, model or style changes."""

    version: str

    async def render(self, descriptions: tuple[str, ...]) -> bytes:
        """Render approved details in a generic illustration style as a static PNG."""
        ...


MAX_IMAGE = 8 * 1024 * 1024
RENDER_SECONDS = 90


def png_uri(raw: bytes) -> str:
    """Accept only non-interlaced 8-bit grayscale/RGB PNGs, optionally with alpha.

    No palettes, extensions, metadata, URLs or executable media. In this subset
    every sample value is legal. Bound inflation and check every scanline filter.
    """
    if (
        not isinstance(raw, bytes)
        or len(raw) > MAX_IMAGE
        or not raw.startswith(b"\x89PNG\r\n\x1a\n")
    ):
        raise ValueError
    pos = 8
    compressed = bytearray()
    stride = 0
    while pos + 12 <= len(raw):
        size, kind = struct.unpack_from(">I4s", raw, pos)
        stop = pos + 8 + size
        if stop + 4 > len(raw) or zlib.crc32(raw[pos + 4 : stop]) != int.from_bytes(
            raw[stop : stop + 4], "big"
        ):
            raise ValueError
        content = raw[pos + 8 : stop]
        pos = stop + 4
        if not stride and kind == b"IHDR":
            width, height, bits, color, codec, filtering, interlace = struct.unpack(
                ">IIBBBBB", content
            )
            if not (
                0 < width <= 4096
                and 0 < height <= 4096
                and width * height <= 4194304
                and bits == 8
                and not (codec or filtering or interlace)
            ):
                raise ValueError
            stride = 1 + width * {0: 1, 2: 3, 4: 2, 6: 4}[color]
        elif stride and kind == b"IDAT":
            compressed.extend(content)
        elif kind == b"IEND" and not size and pos == len(raw) and compressed:
            decoder = zlib.decompressobj()
            length = stride * height
            pixels = decoder.decompress(compressed, length + 1)
            if (
                len(pixels) != length
                or not decoder.eof
                or decoder.unused_data
                or max(pixels[::stride]) > 4
            ):
                raise ValueError
            return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        else:
            raise ValueError
    raise ValueError


# Optional, disposable cache, independent of the background pipeline schema.
# A persistent trigger also applies to rollbacks performed while rendering is disabled.
CACHE = """
CREATE TABLE IF NOT EXISTS portrait_cache_v1(
 book_id TEXT REFERENCES books(id) ON DELETE CASCADE,
 subject TEXT, signature TEXT, max_input_end INTEGER, png BLOB NOT NULL,
 PRIMARY KEY(book_id,subject)
);
CREATE TRIGGER IF NOT EXISTS invalidate_portrait_v1 AFTER UPDATE OF cursor ON books
WHEN new.cursor < old.cursor BEGIN
 DELETE FROM portrait_cache_v1 WHERE book_id = new.id AND max_input_end > new.cursor;
END;
"""
# Card capabilities are connection-local. Progress and deletion revoke them atomically.
REFERENCES = """
CREATE TEMP TABLE profile_refs(
 ref TEXT PRIMARY KEY, book_id TEXT, binding TEXT, version TEXT,
 subject TEXT, signature TEXT, max_input_end INTEGER, features TEXT, expires REAL
);
CREATE TEMP TRIGGER forget_profile AFTER DELETE ON main.books BEGIN
 DELETE FROM profile_refs WHERE book_id=old.id;
END;
CREATE TEMP TRIGGER expire_profile AFTER UPDATE OF revision ON main.books
WHEN new.revision != old.revision BEGIN
 DELETE FROM profile_refs WHERE book_id=old.id;
END;
"""


def binding(scope, data):
    return json.dumps(
        [scope.revision, scope.cursor, data.selection.start, data.selection.end, data.candidate]
    )


class Portraits:
    def __init__(self, store, provider: PortraitProvider | None):
        self.store = store
        self.provider = provider
        self.pending = {}
        self.db = store.db
        self.db.executescript(REFERENCES)
        if provider is not None:
            self.db.executescript(CACHE)

    @property
    def version(self):
        if not self.provider or getattr(self.provider, "mode", "local") != "local":
            return ""
        return self.provider.version

    def issue(self, scope, data, card):
        card.update(service="local" if self.version else "disabled", profile_ref=None, image=None)
        if card["choices"]:
            return card
        details = card["appearance"]
        subject = json.dumps([card["name"], data.candidate])
        evidence = [[i["value"], i["source"], i.get("via"), i["max_input_end"]] for i in details]
        signature = hashlib.sha256(
            json.dumps([self.version, evidence], sort_keys=True).encode()
        ).hexdigest()
        end = max((i["max_input_end"] for i in details), default=0)
        features = [i["value"] for i in details]
        if details:
            person = data.selection
            approved = PortraitSource(
                scope,
                (person.start, person.end),
                tuple((i["source"]["start"], i["source"]["end"]) for i in details),
                max(end, person.end),
            )
            excerpts = approved.excerpts(self.store.visible(scope.book_id, scope.revision))
            if any(value not in quote for value, quote in zip(features, excerpts, strict=True)):
                raise Problem("PROFILE_EXPIRED", 422)
        ref = token_urlsafe(24)
        with self.db:
            self.db.execute(
                "DELETE FROM profile_refs WHERE expires<=? OR rowid IN "
                "(SELECT rowid FROM profile_refs ORDER BY rowid DESC LIMIT -1 OFFSET 63)",
                (time.monotonic(),),
            )
            self.db.execute(
                "INSERT INTO profile_refs VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    ref,
                    scope.book_id,
                    binding(scope, data),
                    self.version,
                    subject,
                    signature,
                    end,
                    json.dumps(features),
                    time.monotonic() + 900,
                ),
            )
        card["profile_ref"] = ref
        if features and self.version:
            card["image"] = self.cached(scope, subject, signature)
        return card

    def cached(self, scope, subject, signature):
        row = self.db.execute(
            "SELECT png FROM portrait_cache_v1 WHERE book_id=? AND subject=? "
            "AND signature=? AND max_input_end<=?",
            (scope.book_id, subject, signature, scope.cursor),
        ).fetchone()
        if row:
            try:
                return png_uri(row[0])
            except (ValueError, KeyError, zlib.error, struct.error):
                return None

    def reviewed(self, scope, data):
        self.store.meta(scope.book_id, scope.revision)
        row = self.db.execute(
            "SELECT * FROM profile_refs WHERE ref=? AND book_id=? AND binding=? "
            "AND expires>? AND max_input_end<=?",
            (data.profile_ref, scope.book_id, binding(scope, data), time.monotonic(), scope.cursor),
        ).fetchone()
        if not row:
            raise Problem("PROFILE_EXPIRED", 422)
        if row["version"] != self.version:
            raise Problem("PORTRAIT_CONFIG_CHANGED", 422)
        if not row["max_input_end"]:
            raise Problem("NO_APPEARANCE", 422)
        if not self.version:
            raise Problem("PORTRAIT_DISABLED", 503)
        return row

    async def render(self, scope, data):
        row = self.reviewed(scope, data)
        features = tuple(json.loads(row["features"]))
        try:
            async with asyncio.timeout(RENDER_SECONDS):
                raw = await self.provider.render(features)
                image = await asyncio.to_thread(png_uri, raw)
        except (
            OSError,
            httpx.HTTPError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            zlib.error,
            struct.error,
        ):
            raise Problem("PORTRAIT_FAILED", 502) from None

        self.reviewed(scope, data)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO portrait_cache_v1 VALUES(?,?,?,?,?)",
                (scope.book_id, row["subject"], row["signature"], row["max_input_end"], raw),
            )
        return image

    async def close(self):
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def generate(self, key, data):
        scope = self.store.visible(key, data.revision).scope
        row = self.reviewed(scope, data)
        subject, signature = row["subject"], row["signature"]
        image = self.cached(scope, subject, signature)
        if not image:
            token = (scope, subject, signature)
            task = self.pending.get(token)
            if task is None:
                task = asyncio.create_task(self.render(scope, data))
                self.pending[token] = task

                def forget(done):
                    self.pending.pop(token, None)
                    if not done.cancelled():
                        done.exception()  # Retrieve failures even if every waiting tab closed.

                task.add_done_callback(forget)
            try:
                image = await asyncio.shield(task)
            finally:
                self.reviewed(scope, data)
        return dict(**scope.fields(), profile_ref=data.profile_ref, image=image)
