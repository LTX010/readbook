"""Materialize quotations and labels exclusively from the authorized prefix."""

from ...rules import label
from ...text import Prefix, Problem


def citations(prefix: Prefix, spans):
    if len(spans) > 3 or any(not 0 <= a < b <= prefix.scope.cursor for a, b in spans):
        raise Problem()
    return [
        {
            "start": a,
            "end": b,
            "text": prefix.text[a:b],
            "line": prefix.line_at(a),
            "kind": label(prefix.text[a:b]),
        }
        for a, b in sorted(set(spans))
    ]
