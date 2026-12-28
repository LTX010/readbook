"""Materialize quotations and labels exclusively from the authorized prefix."""

from ...text import Prefix, Problem
from ..guardrails.budget import MAX_CITATIONS
from ..language import label


def citation_kind(text):
    """Respect explicit attribution, including the narrator's dialogue tag."""
    kind = label(text)
    if kind != "QUOTE":
        return kind
    if "推测" in text or "猜想" in text:
        return "GUESS"
    if "转述" in text or "据传" in text or "传闻" in text:
        return "REPORTED"
    return kind


def citations(prefix: Prefix, spans):
    if len(spans) > MAX_CITATIONS or any(not 0 <= a < b <= prefix.scope.cursor for a, b in spans):
        raise Problem()
    return [
        {
            "start": a,
            "end": b,
            "text": prefix.text[a:b],
            "line": prefix.line_at(a),
            "kind": citation_kind(prefix.text[a:b]),
        }
        for a, b in sorted(set(spans))
    ]
