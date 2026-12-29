"""BM25 over the complete passages of one book's confirmed prefix."""

import math
import re
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict
from dataclasses import dataclass
from heapq import nsmallest

K1 = 1.2
B = 0.55
LOCAL_RADIUS = 2500
MAX_TERMS = 128
MAX_QUERY_CLUES = 16
MAX_POSTINGS = 200_000
FILLERS = re.compile("为什么|是不是|是什么|有多少|怎么样|什么|多少|哪个|哪些|怎么|如何|是否|一共")
QUANTITY = re.compile("多少|几[次场岁页人天件张个成斤两倍年分钟]")
NUMBER_REPLY = re.compile(
    r"[“「]第?[零〇一二两三四五六七八九十百千万亿点0-9,.，]+[\w]{0,4}[。！!.…]*[”」]"
)


def query_terms(question, anchor, *, bounded=False):
    # Overlapping bigrams need no external dictionary for new names and places.
    # The exact selected phrase (including single characters) is scored separately.
    focus = FILLERS.sub(" ", question.replace(anchor, " ") if anchor else question)
    terms = list(dict.fromkeys(re.findall(r"(?=(\w\w))", focus)))
    if bounded and len(terms) > MAX_QUERY_CLUES:
        # Sample across the entire question so the last subgoal is represented.
        terms = [
            terms[i * (len(terms) - 1) // (MAX_QUERY_CLUES - 1)] for i in range(MAX_QUERY_CLUES)
        ]
    return sorted(set(terms) - {anchor})


@dataclass(slots=True)
class _Posting:
    # Terms are refreshed lazily. Different entries can have different cursors.
    cursor: int
    tail: int
    stable_docs: int
    hits: dict[int, int]


class BM25Index:
    """Keep only offsets and bounded, lazy posting lists. Never store the book body."""

    def __init__(self):
        self._reset()

    def _reset(self):
        self.starts = array("I")
        self.ends = array("I")
        self.sections = array("I")
        self.headings = array("I")
        self.stable_docs = 0
        self.total_length = 0
        self.cursor = self.tail = 0
        self.cache = OrderedDict()
        self.cached_size = 0

    def update(self, text, split, *, heading=None):
        """Append complete lines. A clipped final line must be split again on advance."""
        if len(text) == self.cursor:
            return
        if len(text) < self.cursor:
            self._reset()
        while len(self.starts) > self.stable_docs:
            self.total_length -= self.ends.pop() - self.starts.pop()
            self.sections.pop()
        while self.headings and self.headings[-1] >= self.tail:
            self.headings.pop()
        for a, b in split(text, self.tail, len(text)):
            if heading and text[a] in "第【Cc" and heading.fullmatch(text[a:b].strip("【】")):
                self.headings.append(a)
                continue
            self.starts.append(a)
            self.ends.append(b)
            self.sections.append(len(self.headings))
            self.total_length += b - a
        self.tail = max(self.tail, text.rfind("\n", self.tail) + 1)
        self.stable_docs = bisect_right(self.ends, self.tail)
        self.cursor = len(text)

    def postings(self, text, token):
        """Extend a cached posting only from its last unsealed line."""
        entry = self.cache.get(token)
        if entry and entry.cursor == self.cursor:
            self.cache.move_to_end(token)
            return entry.hits
        if entry:
            del self.cache[token]
            frequencies = entry.hits
            self.cached_size -= len(frequencies)
            # Scanning left to right inserts document IDs in increasing order.
            while frequencies and next(reversed(frequencies)) >= entry.stable_docs:
                frequencies.popitem()
            start = entry.tail
        else:
            frequencies = {}
            start = 0
        pos = text.find(token, start)
        while pos >= 0:
            doc = bisect_right(self.starts, pos) - 1
            if doc >= 0 and pos + len(token) <= self.ends[doc]:
                frequencies[doc] = frequencies.get(doc, 0) + 1
            pos = text.find(token, pos + 1)
        if len(frequencies) <= MAX_POSTINGS:
            while (
                len(self.cache) >= MAX_TERMS or self.cached_size + len(frequencies) > MAX_POSTINGS
            ):
                _, evicted = self.cache.popitem(last=False)
                self.cached_size -= len(evicted.hits)
            self.cache[token] = _Posting(self.cursor, self.tail, self.stable_docs, frequencies)
            self.cached_size += len(frequencies)
        return frequencies

    def scores(self, text, tokens):
        """Document length in Unicode characters, with prefix-local IDF and average length."""
        count = len(self.starts)
        if not count:
            return {}
        average = self.total_length / count
        scores = {}
        for token in tokens:
            hits = self.postings(text, token)
            df = len(hits)
            idf = math.log1p((count - df + 0.5) / (df + 0.5))
            for doc, tf in hits.items():
                length = self.ends[doc] - self.starts[doc]
                norm = K1 * (1 - B + B * length / average)
                scores[doc] = scores.get(doc, 0.0) + idf * tf * (K1 + 1) / (tf + norm)
        return scores

    def matching(self, text, words, required):
        """Enumerate candidate passages, never combining hits from different documents."""
        # A required clue is a lossless filter. Intersect short lists before
        # testing other terms, then leave the sentence/role tests to the caller.
        must = [self.postings(text, word) for word in words if word in required]
        if must:
            must.sort(key=len)
            docs = (doc for doc in reversed(must[0]) if all(doc in hits for hits in must[1:]))
        else:
            counts = Counter()
            for word in words:
                counts.update(self.postings(text, word).keys())
            docs = (doc for doc in sorted(counts, reverse=True) if counts[doc] * 2 >= len(words))
        for doc in docs:
            yield self.starts[doc], self.ends[doc]

    def keyword_hits(self, text, terms, limit, *, anchor=""):
        """BM25 union of literal posting lists. An anchor match boosts, never excludes."""
        if not terms or limit <= 0:
            return []
        scores = self.scores(text, terms)
        anchors = self.postings(text, anchor) if anchor else ()
        docs = nsmallest(limit, scores, key=lambda i: (i not in anchors, -scores[i], i))
        return [(self.starts[i], self.ends[i]) for i in docs]

    def rank(self, text, term, question, position, limit, cues, *, for_model=False):
        anchors = self.scores(text, [term])
        if not anchors:
            if for_model:
                # The selection itself can be in an excluded heading.
                return self.keyword_hits(text, query_terms(question, term, bounded=True), 2 * limit)
            return []
        tokens = query_terms(question, term, bounded=for_model)
        topical = self.scores(text, tokens)
        speech = set()
        for cue in cues:
            speech.update(self.postings(text, term + cue))

        def order(doc):
            value = topical.get(doc, 0)
            if doc in anchors:
                # A speaker and an informative reply may be in separate
                # paragraphs. Repeated mentions do not stack context boosts.
                adjacent = 0
                for other in (doc - 1, doc + 1, doc - 2, doc + 2):
                    neighbour = topical.get(other, 0)
                    if neighbour > adjacent and self.sections[other] == self.sections[doc]:
                        adjacent = neighbour
                value += 0.5 * (anchors[doc] + adjacent)
            return (doc not in speech, -value, abs(self.starts[doc] - position), doc)

        # Search all mentions, then expand around the best ones for dialogue,
        # omitted subjects and adjacent records. Bound the expansion, not recall depth.
        hits = nsmallest(2 * limit, anchors, key=order)
        pool = set(hits)
        for doc in hits:
            pool.update(
                i
                for i in range(max(0, doc - 2), min(len(self.starts), doc + 3))
                if self.sections[i] == self.sections[doc]
            )
        if for_model and limit > 1:
            # Independent hits can carry just one clue, even in a distant chapter.
            pool.update(nsmallest(limit, topical, key=lambda i: (-topical[i], i)))
        elif limit > 1 and len(tokens) > 1 and topical:
            # The offline reader also checks coverage and locally revealed aliases.
            best = max(topical, key=topical.get)
            if best not in pool and self._coverage(text, tokens, best) >= 2:
                pool.add(best)
            first = bisect_left(self.starts, position - LOCAL_RADIUS)
            stop = bisect_right(self.starts, position + LOCAL_RADIUS)
            strength, _, local = max(
                (
                    (self._coverage(text, tokens, i), topical[i], i)
                    for i in range(first, stop)
                    if i in topical and i not in pool
                ),
                default=(0, 0, None),
            )
            if strength >= 2:
                pool.add(local)
        ranked = sorted(pool, key=order)
        # A pair of strong records should not evict all mentions of the
        # selection in a two-slot follow-up search.
        if not any(doc in anchors for doc in ranked[:limit]):
            ranked.remove(hits[0])
            ranked.insert(limit - 1, hits[0])
        if not for_model:
            if limit >= 2 and QUANTITY.search(question):
                self._pair_number_reply(text, ranked, anchors, limit)
            if limit > 1 and len(tokens) > 1:
                self._fill_records(text, tokens, topical, ranked, anchors, limit)
        return [(self.starts[i], self.ends[i]) for i in ranked]

    def _fill_records(self, text, tokens, topical, ranked, anchors, limit):
        # Only replace neighbours with no query support. Keep anchors, local
        # dialogue and previously ranked records in their original order.
        protected = [
            i
            for i in ranked[:limit]
            if i in anchors
            or i in topical
            or NUMBER_REPLY.fullmatch(text[self.starts[i] : self.ends[i]])
        ]
        if len(protected) == limit:
            return
        covered = set()
        for doc in protected:
            line = text[self.starts[doc] : self.ends[doc]]
            covered.update(t for t in tokens if t in line)
        extra = []
        for doc in nsmallest(2 * limit, topical, key=lambda i: (-topical[i], i)):
            if doc in ranked[:limit]:
                continue
            line = text[self.starts[doc] : self.ends[doc]]
            words = {t for t in tokens if t in line}
            if len(words) >= 2 and words - covered:
                extra.append(doc)
                covered.update(words)
                if len(protected) + len(extra) == limit:
                    break
        if extra:
            ranked[:] = (
                protected + extra + [i for i in ranked if i not in protected and i not in extra]
            )

    def _coverage(self, text, tokens, doc):
        passage = text[self.starts[doc] : self.ends[doc]]
        return sum(token in passage for token in tokens)

    def _pair_number_reply(self, text, ranked, anchors, limit):
        # A quoted amount often has no shared tokens with the question. Keep
        # one answer beside a high-ranked mention, never replace its source.
        slots = {doc: slot for slot, doc in enumerate(ranked)}
        for slot, doc in enumerate(ranked[: limit - 1]):
            if doc not in anchors:
                continue
            for other in (doc - 1, doc + 1, doc - 2, doc + 2):
                if other not in slots or self.sections[doc] != self.sections[other]:
                    continue
                if NUMBER_REPLY.fullmatch(text[self.starts[other] : self.ends[other]]):
                    if slots[other] >= limit:
                        ranked.insert(slot + 1, ranked.pop(slots[other]))
                    return
