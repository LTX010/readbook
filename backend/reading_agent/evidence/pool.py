"""Request-local evidence IDs and alternative, acyclic provenance chains."""

from ..contracts import Evidence, EvidenceSpan, Origin, Rejected
from ..guardrails.budget import MAX_CHARS, MAX_CITATIONS, MAX_QUOTES
from ..observations import observer
from .citations import citation_kind


class EvidencePool:
    def __init__(self, scope=None, processing_version=None):
        self.scope = scope
        self.processing_version = processing_version
        self.spans: dict[str, EvidenceSpan] = {}
        self.evidence: dict[str, Evidence] = {}
        self.chars = 0

    def _validate_source(self, edge, cursor):
        if self.scope and any(
            key in edge and edge[key] != getattr(self.scope, key) for key in ("book_id", "revision")
        ):
            raise Rejected("invalid_action")
        if (
            self.processing_version is not None
            and edge.get("processing_version", self.processing_version) != self.processing_version
        ):
            raise Rejected("invalid_action")
        if not 0 <= edge["start"] < edge["end"] <= edge["max_input_end"] <= cursor:
            if trace := observer.get():
                trace.invalid_candidate((edge["start"], edge["end"]))
            raise Rejected("invalid_action")

    def register_evidence(self, spans, *, cursor, count, budget, action=None, edges=(), text=None):
        if self.scope and cursor != self.scope.cursor:
            raise Rejected("invalid_action")
        source = action.source if action else ""
        parents = self.visible_origins(source, cursor) if source else ()
        if source and not parents:
            raise Rejected("invalid_action")
        limits = {}
        for edge in edges:
            self._validate_source(edge, cursor)
            span = (edge["start"], edge["end"])
            # Distinct records from the same lookup can use different input windows.
            limits.setdefault(span, set()).add(edge["max_input_end"])
        ids = {}
        known = {span: eid for eid, span in self.spans.items()}
        count = min(count, MAX_QUOTES - len(known))
        budget = min(budget, MAX_CHARS - self.chars)
        for a, b in spans:
            bounds = sorted(limits.get((a, b), (b,)))
            limit = bounds[-1]
            if not 0 <= a < b <= limit <= cursor or (text is not None and b > len(text)):
                if trace := observer.get():
                    trace.invalid_candidate((a, b))
                raise Rejected("invalid_action")
            if (a, b) not in known:
                if count <= 0 or b - a > budget:
                    continue
                eid = f"E{len(self.spans) + 1}"
                self.spans[eid] = (a, b)
                known[a, b] = eid
                self.chars += b - a
                budget -= b - a
                count -= 1
            eid = known[a, b]
            kind = citation_kind(text[a:b]) if text is not None else "QUOTE"
            item = self.evidence.setdefault(eid, Evidence(a, b, limit, kind))
            tool = action.tool if action else ""
            if tool:
                item.tools.add(tool)
            ids[a, b] = eid
            # Rediscovery along an existing chain is a hit, never a new
            # justification for its own ancestor. Freeze each route at lookup
            # time so a later disclosure cannot rewrite the earlier route.
            if source:
                if source == eid:
                    continue
                routes = [
                    Origin(tool, (*origin.dependencies, source), max(origin.max_input_end, bound))
                    for origin in parents
                    if eid not in origin.dependencies
                    for bound in bounds
                ]
                if routes:
                    item.sources.add(source)
            else:
                routes = [Origin(tool, (), bound) for bound in bounds]
            for route in routes:
                if route not in item.origins:
                    item.origins.append(route)
                item.max_input_end = max(item.max_input_end, route.max_input_end)
        return ids

    def _valid_chain(self, dependencies, limit):
        # Walk from parent to root. Each edge must inherit its own ancestors'
        # bounds, even if the final passage has a larger input window.
        for i in reversed(range(len(dependencies))):
            dep = dependencies[i]
            item = self.evidence.get(dep)
            if not item or self.spans.get(dep) != (item.start, item.end):
                return False
            available = [
                parent.max_input_end
                for parent in item.origins
                if parent.dependencies == dependencies[:i]
                and 0 <= item.start < item.end <= parent.max_input_end <= limit
            ]
            if not available:
                return False
            limit = max(available)
        return True

    def visible_origins(self, eid, cursor):
        """A raw hit can survive rollback even if a derived association cannot."""
        item = self.evidence.get(eid)
        if (
            not item
            or self.spans.get(eid) != (item.start, item.end)
            or not 0 <= item.start < item.end <= cursor
        ):
            return ()
        return tuple(
            route
            for route in item.origins
            if item.end <= route.max_input_end <= cursor
            and eid not in route.dependencies
            and len(set(route.dependencies)) == len(route.dependencies)
            and self._valid_chain(route.dependencies, route.max_input_end)
        )

    def within_scope(self, spans, cursor):
        """Check registered ranges and the inherited bound of this attempt."""
        if self.scope and cursor != self.scope.cursor:
            return False
        allowed = {
            self.spans[eid]
            for eid, item in self.evidence.items()
            if self.spans.get(eid) == (item.start, item.end)
            and item.end <= item.max_input_end <= cursor
            and self.visible_origins(eid, cursor)
        }
        return all(span in allowed for span in spans)

    def select(self, ids, *, limit=MAX_CITATIONS):
        if len(ids) > limit or len(ids) != len(set(ids)) or not set(ids) <= self.spans.keys():
            raise Rejected("invalid_selection")
        return [self.spans[eid] for eid in ids]
