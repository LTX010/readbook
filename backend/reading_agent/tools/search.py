"""Search, relationship and position lookups for a single reading snapshot."""

from itertools import zip_longest

from ...text import Prefix
from ..contracts import FactLookup, Span
from ..evidence.citations import citations
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES
from ..language import ASK_SPEECH, SPEECH_MARKERS
from .events import remembered_events
from .person import person_passages
from .relations import lookup_relations
from .unbound import plot_candidates, question_hits


class ReadingTools:
    """No open-file, SQL, arbitrary URL or progress-changing tool is exposed."""

    def __init__(
        self,
        prefix: Prefix,
        selection,
        get_links: FactLookup | None,
        calls=None,
        *,
        covered=None,
        events=None,
        indexed=None,
        pipeline=None,
    ):
        self.prefix = prefix
        self.sel = selection
        self.term = prefix.selection(selection) if selection is not None else ""
        self.get_links = get_links
        self.covered = covered
        self.events = events
        self.indexed = indexed
        self.processing_version = pipeline
        self.calls = ["check_scope"] if calls is None else calls

    def focus(self, selection: Span):
        return ReadingTools(
            self.prefix,
            selection,
            self.get_links,
            self.calls,
            covered=self.covered,
            events=self.events,
            indexed=self.indexed,
            pipeline=self.processing_version,
        )

    def mentions(self, before=None):
        self.calls.append("mentions")
        return self.prefix.mentions(self.sel, before)

    def search(self, question, limit=MAX_QUOTES, budget=MAX_CHARS, *, query_terms=None):
        self.calls.append("search")
        if query_terms is not None:
            return self._model_search(question, query_terms, limit, budget)
        if self.sel is None:
            return plot_candidates(self.prefix, question, limit, budget)
        cues = SPEECH_MARKERS if ASK_SPEECH.search(question) else ()
        return self.prefix.candidates(self.sel, question, limit, budget, cues)

    def _model_search(self, question, hints, limit, budget):
        """Keep the original ranking alongside a bounded, optional rewrite."""
        if limit <= 0 or budget <= 0:
            return []
        if self.sel is None:
            original = question_hits(self.prefix, question, limit)
        else:
            original = self.prefix.candidates(self.sel, question, limit, budget, for_model=True)
        expanded = (
            self.prefix.keyword_candidates(hints, 2 * limit, anchor=self.term) if hints else []
        )
        # Alternate ranked hits instead of comparing scores from different queries.
        # Never collapse identical sentences at distinct reading positions.
        spans = []
        for pair in zip_longest(original, expanded):
            for span in pair:
                if span is None or span in spans:
                    continue
                size = span[1] - span[0]
                if size <= budget:
                    spans.append(span)
                    budget -= size
                    if len(spans) == limit:
                        return spans
        return spans

    def person(self, limit=MAX_QUOTES):
        self.calls.append("person")
        return person_passages(self.prefix, self.sel, limit)

    def memory_ready(self):
        return bool(self.covered and self.covered(self.prefix.scope))

    def memory(self):
        self.calls.append("memory")
        if self.get_links is None:
            return []
        return remembered_events(self.prefix, self.term, self.get_links)

    def relations(self, *, predicate=None, incoming=None, question="", with_bounds=False):
        return lookup_relations(
            self, predicate=predicate, incoming=incoming, question=question, with_bounds=with_bounds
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
