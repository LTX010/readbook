"""Search, relationship and position lookups for a single reading snapshot."""

from ...evidence import plot_candidates
from ...rules import ASK_SPEECH, SPEECH_MARKERS, literal_links
from ...text import Prefix
from ..contracts import Span
from ..evidence.citations import citations
from .relations import matches_transfer, transferred


class ReadingTools:
    """No open-file, SQL, arbitrary URL or progress-changing tool is exposed."""

    def __init__(self, prefix: Prefix, selection, get_links, calls=None):
        self.prefix = prefix
        self.sel = selection
        self.term = prefix.selection(selection) if selection is not None else ""
        self.get_links = get_links
        self.calls = ["check_scope"] if calls is None else calls

    def focus(self, selection: Span):
        return ReadingTools(self.prefix, selection, self.get_links, self.calls)

    def mentions(self, before=None):
        self.calls.append("mentions")
        return self.prefix.mentions(self.sel, before)

    def search(self, question, limit=8, budget=2200):
        self.calls.append("search")
        if self.sel is None:
            return plot_candidates(self.prefix, question, limit, budget)
        cues = SPEECH_MARKERS if ASK_SPEECH.search(question) else ()
        return self.prefix.candidates(self.sel, question, limit, budget, cues)

    def relations(self, *, prioritize=True, predicate=None, incoming=None, question=""):
        self.calls.append("relations")
        spans = self.search("")
        if question and predicate:
            # Middle chapters may be outside the first/last mention window.
            spans = sorted(set(spans + self.search(question)))
        positions = [a for a, b in spans] + [self.sel.start] if prioritize else []
        found = self.get_links(
            self.prefix.scope, self.term, positions, predicate=predicate, incoming=incoming
        )
        literal = [
            edge
            for edge in literal_links(self.prefix.text, spans, self.term)
            if (predicate is None or edge[1] == predicate)
            and (incoming is None or (edge[2] == self.term) == incoming)
        ]
        links = sorted(set(found + literal), key=lambda v: (-v[4], v[0], v[1], v[2]))
        if predicate == "GIVE":
            links = [
                link
                for link in links
                if matches_transfer(question, self.prefix.text[link[3] : link[4]], link[0], link[2])
            ]
            item = transferred(question)
            if not links and item and item not in {"它", "他", "她"}:
                # A common speaker or a repeated question may have filled the
                # ranked window. Probe actual co-occurrences, newest first.
                clues = (self.term, item)
                text = self.prefix.text
                candidates = self.prefix.matching_passages(clues, clues)
                for edge in literal_links(text, candidates, self.term):
                    sub, verb, obj, a, b = edge
                    if verb != "GIVE" or (incoming is not None and (obj == self.term) != incoming):
                        continue
                    if matches_transfer(question, text[a:b], sub, obj):
                        links.append(edge)
                        if len(links) == 8:
                            break
        return [
            {"subject": s, "predicate": p, "object": o, "start": a, "end": b}
            for s, p, o, a, b in links[:8]
            if 0 <= a < b <= self.prefix.scope.cursor
        ]

    def context(self, start, end, *, complete=False):
        self.calls.append("source")
        if complete:
            return next(
                ((a, b) for a, b in self.prefix.nearby(start) if a <= start and end <= b),
                None,
            )
        text = self.prefix.text
        return (
            max(start - 100, text.rfind("\n", 0, start) + 1),
            min(
                end + 100,
                len(text),
                text.find("\n", end) if "\n" in text[end : end + 100] else len(text),
            ),
        )

    def verify(self, spans):
        self.calls.append("verify")
        return citations(self.prefix, spans)
