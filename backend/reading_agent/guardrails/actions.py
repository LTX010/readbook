"""Resolve planner references exclusively against this request's evidence."""

from ..contracts import Rejected, Span


def resolve(tools, spans, action):
    # Echoing the anchor must keep its original position, even for previous.
    if not action.source and action.term in ("", tools.term):
        return tools
    if action.source not in spans or not action.term or any(c.isspace() for c in action.term):
        raise Rejected("invalid_action")
    a, b = spans[action.source]
    pos = tools.prefix.text.find(action.term, a, b)
    if pos < 0:
        raise Rejected("invalid_action")
    return tools.focus(Span(pos, pos + len(action.term)))
