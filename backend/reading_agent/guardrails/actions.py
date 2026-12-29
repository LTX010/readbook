"""Resolve planner references exclusively against this request's evidence."""

from dataclasses import dataclass

from ..contracts import Rejected, Span


@dataclass(frozen=True)
class ActionScope:
    """Authorized actions at the question and at this attempt's visible sources."""

    root: tuple[str, ...]
    follow: tuple[str, ...]
    sources: tuple[str, ...]
    rewrite_only: bool = False

    @classmethod
    def from_context(cls, data):
        # Question, intent, observation links and goal text never confer a capability.
        available = tuple(data["tools"]) if data.get("remaining", 1) else ()
        search = tuple(t for t in available if t == "search")
        source = data.get("replan_source")
        rewrite = data.get("rewrite_only", False)
        root = available if data["anchor"] and not rewrite else search
        # None permits either route, "" pins a correction to the question.
        sources = tuple(eid for eid in data["evidence"] if not rewrite and source in (None, eid))
        return cls(() if source else root, available if sources else (), sources, rewrite)

    @property
    def tools(self):
        return tuple(dict.fromkeys((*self.root, *self.follow)))

    def check(self, action):
        if action.tool == "finish":
            if action.source or action.term:
                raise Rejected("invalid_action")
            return
        if action.source:
            if action.source not in self.sources or not action.term:
                raise Rejected("invalid_action")
            allowed = self.follow
        else:
            allowed = self.root
        if action.tool not in allowed:
            raise Rejected("tool_unavailable")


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
