"""Positions in public API and storage are half-open Python Unicode indices."""

import re
from array import array
from bisect import bisect_right
from dataclasses import dataclass, field

from .bm25 import BM25Index

MAX_BYTES = 50 * 1024 * 1024
HEADING = re.compile(
    r"^[ \t　]*(?:第[ \t　]*[0-9零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾]+"
    r"[ \t　]*[章节回卷]|chapter[ \t]+\d+)(?P<title>[^\n]{0,80})$",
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
        self._bm25 = BM25Index()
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

    def chapter_bounds(self, chapter):
        if not 1 <= chapter <= len(self.starts):
            raise Problem()
        start = self.starts[chapter - 1]
        stop = self.starts[chapter] if chapter < len(self.starts) else len(self.text)
        return start, stop

    def chapter_titles(self):
        titles = []
        for start in self.starts:
            if start == 0:
                # Import folds leading blank lines into the first chapter.
                first = re.search(r"\S", self.text)
                if first:
                    start = self.text.rfind("\n", 0, first.start()) + 1
            heading = HEADING.match(self.text, start)
            titles.append(heading["title"].strip() if heading else "")
        return titles

    def page(self, start, limit, chapter):
        if chapter is not None:
            start, _ = self.chapter_bounds(chapter)
        if not 0 <= start <= len(self.text):
            raise Problem()
        start = min(start, len(self.text) - 1)
        base, stop = self.chapter_bounds(bisect_right(self.starts, start))
        start = base + ((start - base) // limit) * limit
        end = min(stop, start + limit)
        return dict(
            start=start,
            end=end,
            text=self.text[start:end],
            **self.position(start),
            chapter_start=base,
            chapter_end=stop,
            read_seconds=min(10, 1 + (stop - base + 499) // 500),
        )

    def prefix(self, snap):
        if snap.cursor < self._bm25.cursor:
            self._bm25 = BM25Index()
        return Prefix(self.text[: snap.cursor], snap, self.lines, self._bm25)


@dataclass
class Prefix:
    text: str
    scope: Snapshot
    lines: array
    _bm25: BM25Index = field(default_factory=BM25Index, repr=False, compare=False)

    def selection(self, sel):
        if not 0 <= sel.start < sel.end <= len(self.text) or sel.end - sel.start > 24:
            raise Problem()
        term = self.text[sel.start : sel.end]
        if re.search(r"\s", term):
            raise Problem()
        return term

    def line_at(self, offset):
        return bisect_right(self.lines, offset)

    def excerpt(self, start, end, radius=42):
        if not 0 <= start < end <= len(self.text):
            raise Problem()
        return {
            "start": start,
            "end": end,
            "text": self.text[start:end],
            "line": self.line_at(start),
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

    def by_clues(self, words, limit, budget):
        """Rank partial hits for direct questions lacking a confirmed subject."""
        if not words or limit <= 0 or budget <= 0:
            return []
        self._bm25.update(self.text, search_passages, heading=HEADING)
        return self._bm25.by_clues(self.text, words, limit, budget)

    def matching_passages(self, words, required):
        self._bm25.update(self.text, search_passages, heading=HEADING)
        yield from self._bm25.matching(self.text, words, required)

    def candidates(self, sel, question, limit=8, budget=2200, cues=()):
        term = self.selection(sel)
        if limit <= 0 or budget <= 0:
            return []
        if question:
            self._bm25.update(self.text, search_passages, heading=HEADING)
            ranked = self._bm25.rank(self.text, term, question, sel.start, limit, cues)
        else:
            ranked = self._relation_context(sel, term)
        chosen = []
        for a, b in ranked:
            if b - a <= budget:
                chosen.append((a, b))
                budget -= b - a
            if len(chosen) == limit:
                break
        # Keep BM25 order for the evidence filter. Public citations are sorted
        # by offset when verified, and relation probes retain chronological order.
        return chosen if question else sorted(chosen)

    def _relation_context(self, sel, term):
        """Unscored relation probes use their original nearest-mention policy."""
        anchors = {self.text.find(term), sel.start}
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
        return sorted(
            spans, key=lambda s: (term not in self.text[s[0] : s[1]], abs(s[0] - sel.start), s[0])
        )


def search_passages(text, start, end):
    """Only retrieval tolerates a dropped closing quote in a terminated TXT paragraph."""
    return sentences(text, start, end, for_search=True)


def sentences(text, start, end, *, for_search=False):
    # Keep paragraph-level dialogue together whenever possible, including its speaker.
    out = []
    for line in text[start:end].splitlines(keepends=True):
        value = line.strip()
        a = start + len(line) - len(line.lstrip())
        start += len(line)
        if not value:
            continue
        if len(value) <= 480 and (line.endswith("\n") or TERMINAL.search(value)):
            missing = 0
            if "“" in value:
                missing += max(0, value.count("“") - value.count("”"))
            if "「" in value:
                missing += max(0, value.count("「") - value.count("」"))
            # Some TXT editions use an ellipsis in place of a closing quote.
            # Never infer a line break from the cursor or reach into the suffix.
            if not missing or (
                for_search
                and missing == 1
                and line.endswith("\n")
                and re.search(r"[。！？.!?]…+$", value)
            ):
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
