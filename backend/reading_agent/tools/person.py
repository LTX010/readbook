"""Resolve the literal name at the selected position within the visible prefix."""

from ...text import Prefix
from ..contracts import Span


def person_passages(prefix: Prefix, selection: Span, limit: int):
    """Return the first, previous and latest mentions as sourced passages."""
    matches = prefix.mentions(selection)
    spans = []
    for hit in (matches["first"], matches["previous"], *matches["hits"]):
        if not hit or len(spans) >= limit:
            continue
        start, end = hit["start"], hit["end"]
        span = next(((a, b) for a, b in prefix.nearby(start) if a <= start and end <= b), None)
        if span and span not in spans:
            spans.append(span)
    return spans
