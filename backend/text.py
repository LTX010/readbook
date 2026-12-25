"""Positions in public API and storage are half-open Python Unicode indices."""

import re
from array import array
from bisect import bisect_right
from dataclasses import dataclass

MAX_BYTES = 50 * 1024 * 1024
HEADING = re.compile(
    r"^[ \t　]*(?:第[ \t　]*[0-9零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾]+"
    r"[ \t　]*[章节回卷]|chapter[ \t]+\d+)[^\n]{0,80}$",
    re.IGNORECASE | re.MULTILINE,
)
END = re.compile(r'[。！？!?…]+[”’」』）】"]*|\n')
TERMINAL = re.compile(r'[。！？!?…]+[”’」』）】"]*$')


class Problem(Exception):
    def __init__(self, code="INVALID_RANGE", status=422):
        self.code, self.status = code, status


def decode(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise Problem("FILE_TOO_LARGE", 413)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Problem("INVALID_TEXT") from None
    if not text.strip() or re.search(r"[\x00-\x08\x0b\x0e-\x1f]", text):
        raise Problem("INVALID_TEXT")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def chapters(text: str) -> list[int]:
    starts = [m.start() for m in HEADING.finditer(text)]
    if starts:
        if text[: starts[0]].strip():
            starts.insert(0, 0)
        starts[0] = 0
        return starts
    starts = [0]
    while starts[-1] + 2500 < len(text):
        target = starts[-1] + 2500
        newline = text.find("\n", target, target + 500)
        cut = newline + 1 if newline >= 0 else target
        if cut >= len(text):
            break
        starts.append(cut)
    return starts


@dataclass(frozen=True)
class Snapshot:
    book_id: str
    revision: int
    cursor: int

    def fields(self):
        return vars(self)


class TextIndex:
    """The reader sees pages. Only a clipped Prefix may enter assistant code."""

    def __init__(self, text, starts):
        self.text = text
        self.starts = starts
        self.lines = array("I", [0])
        self.lines.extend(m.end() for m in re.finditer("\n", text))

    def position(self, offset):
        chapter = bisect_right(self.starts, offset)
        paragraph = (
            bisect_right(self.lines, offset)
            - bisect_right(self.lines, self.starts[chapter - 1])
            + 1
        )
        return {"chapter": chapter, "paragraph": paragraph}

    def page(self, start, limit, chapter):
        if chapter is not None:
            if not 1 <= chapter <= len(self.starts):
                raise Problem()
            start = self.starts[chapter - 1]
        if not 0 <= start <= len(self.text):
            raise Problem()
        start = min(start, len(self.text) - 1)
        ch = bisect_right(self.starts, start) - 1
        base = self.starts[ch]
        stop = self.starts[ch + 1] if ch + 1 < len(self.starts) else len(self.text)
        start = base + ((start - base) // limit) * limit
        end = min(stop, start + limit)
        return dict(start=start, end=end, text=self.text[start:end], **self.position(start))

    def prefix(self, snap):
        return Prefix(self.text[: snap.cursor], snap, self.lines)


@dataclass
class Prefix:
    text: str
    scope: Snapshot
    lines: array

    def selection(self, sel):
        if not 0 <= sel.start < sel.end <= len(self.text) or sel.end - sel.start > 24:
            raise Problem()
        term = self.text[sel.start : sel.end]
        if re.search(r"\s", term):
            raise Problem()
        return term

    def excerpt(self, start, end, radius=42):
        if not 0 <= start < end <= len(self.text):
            raise Problem()
        return {
            "start": start,
            "end": end,
            "text": self.text[start:end],
            "line": bisect_right(self.lines, start),
            "left": self.text[max(0, start - radius) : start],
            "right": self.text[end : end + radius],
        }

    def mentions(self, sel, before=None):
        term = self.selection(sel)
        if before is not None and not 0 <= before <= len(self.text):
            raise Problem()

        def item(pos):
            return self.excerpt(pos, pos + len(term)) if pos >= 0 else None

        first = self.text.find(term)
        last = self.text.rfind(term, 0, sel.start)
        hits = []
        bound = len(self.text) if before is None else before
        for _ in range(10):
            pos = self.text.rfind(term, 0, bound)
            if pos < 0:
                break
            hits.append(item(pos))
            bound = pos
        more = bound if self.text.rfind(term, 0, bound) >= 0 else None
        return {
            "term": term,
            "first": item(first),
            "previous": item(last),
            "hits": hits,
            "before": more,
        }

    def nearby(self, pos):
        """Find complete passages around a hit, excluding an unfinished tail."""
        start = max(0, pos - 640)
        if start:
            match = END.search(self.text, start, pos)
            if not match:
                return []
            start = match.end()
        return sentences(self.text, start, min(len(self.text), pos + 640))

    def candidates(self, sel, question, limit=8, budget=2200, cues=()):
        term = self.selection(sel)
        anchors = {self.text.find(term), sel.start}
        # A character's last dialogue may be far outside the recent mentions.
        phrases = [term + cue for cue in cues]
        for phrase in phrases:
            pos = self.text.rfind(phrase)
            if pos >= 0:
                anchors.add(pos)
        for offset in [sel.start, len(self.text)]:
            for _ in range(12):
                offset = self.text.rfind(term, 0, offset)
                if offset < 0:
                    break
                anchors.add(offset)
        spans = set()
        for pos in sorted(anchors):
            parts = self.nearby(pos)
            for i, (a, b) in enumerate(parts):
                if a <= pos < b:
                    spans.update(parts[max(0, i - 1) : i + 2])
        words = {question[i : i + 2] for i in range(len(question) - 1)}

        def score(span):
            a, b = span
            quote = self.text[a:b]
            overlap = sum(word in quote for word in words)
            matched = any(phrase in quote for phrase in phrases)
            return (not matched, -overlap, term not in quote, abs(a - sel.start), a)

        chosen = []
        for a, b in sorted(spans, key=score):
            if b - a <= budget:
                chosen.append((a, b))
                budget -= b - a
            if len(chosen) == limit:
                break
        return sorted(chosen)


def sentences(text, start, end):
    # Keep paragraph-level dialogue together whenever possible, including its speaker.
    out = []
    for line in text[start:end].splitlines(keepends=True):
        value = line.strip()
        a = start + len(line) - len(line.lstrip())
        start += len(line)
        if not value:
            continue
        if len(value) <= 480 and (line.endswith("\n") or TERMINAL.search(value)):
            if not any(value.count(o) > value.count(c) for o, c in [("“", "”"), ("「", "」")]):
                out.append((a, a + len(value)))
            continue
        last = 0
        for match in END.finditer(value):
            piece = value[last : match.end()]
            if piece.count("“") != piece.count("”") or piece.count("「") != piece.count("」"):
                continue
            if len(piece) <= 480:
                out.append((a + last, a + match.end()))
            last = match.end()
    return out


def chunks(text, cursor):
    """Split using only the confirmed prefix, preferring line boundaries."""
    start = 0
    while start < cursor:
        end = min(start + 1800, cursor)
        if end < cursor:
            nl = text.rfind("\n", start + 1200, end)
            if nl >= 0:
                end = nl + 1
            else:
                stop = next(END.finditer(text, end, min(end + 250, cursor)), None)
                if stop:
                    end = stop.end()
        yield start, end
        start = end
