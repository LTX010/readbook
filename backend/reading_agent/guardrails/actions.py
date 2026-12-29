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


def authorize(action, target, seen, *, root=None):
    """Reject missing anchors and duplicate actions before tool execution."""
    name = action.tool
    if target.sel is None and name != "search":
        raise Rejected("invalid_action")
    key = (name, target.term, target.sel.start if name == "previous" else None)
    if name == "search" and (root is not None or action.query_terms):
        # Citing the exact original selection again does not create another root.
        source = "" if root is not None and target.sel == root.sel else action.source
        key = (name, target.term, source, tuple(action.query_terms))
    if key in seen:
        raise Rejected("duplicate")
    seen.add(key)
