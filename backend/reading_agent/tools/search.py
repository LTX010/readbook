"""Search, relationship and position lookups for a single reading snapshot."""

from ...text import Prefix
from ..contracts import Span
from ..evidence.checks.labels import ASK_SPEECH, SPEECH_MARKERS
from ..evidence.citations import citations
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES
from .relations import lookup_relations
from .unbound import plot_candidates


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

    def search(self, question, limit=MAX_QUOTES, budget=MAX_CHARS):
        self.calls.append("search")
        if self.sel is None:
            return plot_candidates(self.prefix, question, limit, budget)
        cues = SPEECH_MARKERS if ASK_SPEECH.search(question) else ()
        return self.prefix.candidates(self.sel, question, limit, budget, cues)

    def relations(self, *, prioritize=True, predicate=None, incoming=None, question=""):
        return lookup_relations(
            self, prioritize=prioritize, predicate=predicate, incoming=incoming, question=question
        )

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
