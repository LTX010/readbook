"""Mutable state is owned by one model or fallback attempt."""

from ... import handoff
from ...comparison import comparison
from ...joint import evidence_groups
from ..contracts import Action, Observation, Rejected
from ..evidence.pool import EvidencePool
from ..guardrails.actions import resolve
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES, MAX_STEPS, search_window
from ..tasks.question import followup, needs_third_lookup, route
from ..tools.registry import lookup


class Session(EvidencePool):
    def __init__(self, tools, question):
        self.tools = tools
        self.question = question
        self.handoff = handoff.request(question)
        super().__init__()
        self.observations: list[Observation] = []
        self.seen = set()

    @property
    def remaining(self):
        if len(self.spans) >= MAX_QUOTES or self.chars >= MAX_CHARS:
            return 0
        return MAX_STEPS - len(self.observations)

    def quote(self, eid):
        a, b = self.spans[eid]
        return self.tools.prefix.text[a:b]

    def payload(self):
        groups = []
        if self.handoff and self.spans:
            path = handoff.evidence(self, self.handoff, self.spans.values())
            if path:
                by_span = {span: eid for eid, span in self.spans.items()}
                groups = [[by_span[span] for span in path]]
        elif self.spans:
            groups = evidence_groups(self)
        return {
            "anchor": self.tools.term,
            "question": self.question,
            "remaining": self.remaining,
            "observations": self.observations.copy(),
            "evidence": {eid: self.quote(eid) for eid in self.spans},
            "reading_order": sorted(self.spans, key=self.spans.get),
            "joint_candidates": groups,
        }

    def repeats_root_search(self, action):
        # Reissuing the same root search yields no new evidence. The planner
        # may stop and choose from the existing results without running it twice.
        return (
            action.tool == "search"
            and not action.source
            and action.term in ("", self.tools.term)
            and any(s["tool"] == "search" and not s["source"] for s in self.observations)
        )

    def selection_payload(self):
        payload = self.payload()
        groups = {
            f"G{i}": tuple(ids) for i, ids in enumerate(payload.pop("joint_candidates"), start=1)
        }
        if groups:
            payload["joint_candidates"] = {key: list(ids) for key, ids in groups.items()}
            members = {eid for ids in groups.values() for eid in ids}
            payload["selectable_ids"] = list(groups) + [i for i in self.spans if i not in members]
        return payload, groups

    def trace(self):
        # Public trace omits arguments, raw model output and unselected quotes.
        return [{k: step[k] for k in ("tool", "source", "ids")} for step in self.observations]

    def resolve(self, action):
        return resolve(self.tools, self.spans, action)

    def execute(self, action: Action, *, single=False, relation_question=""):
        if not self.remaining:
            raise Rejected("budget")
        target = self.resolve(action)
        name = action.tool
        if target.sel is None and name != "search":
            raise Rejected("invalid_action")
        key = (name, target.term, target.sel.start if name == "previous" else None)
        if key in self.seen:
            raise Rejected("duplicate")
        self.seen.add(key)

        plain = (
            not single
            and not self.observations
            and name == "search"
            and route(self.question) == "search"
            and not comparison(self.question)
        )

        count, budget = search_window(
            size=len(self.spans),
            chars=self.chars,
            steps=len(self.observations),
            single=single,
            plain=plain,
            reserve_third=needs_third_lookup(self.question),
        )
        if name == "relations" and not relation_question:
            plan = followup(self.question)
            if plan:
                relation_question = plan[2] if action.source else plan[0]
            elif route(self.question) == "relations":
                relation_question = self.question
        spans, edges = lookup(
            target,
            name,
            question=self.question,
            relation_question=relation_question,
            single=single,
            plain=plain,
            count=count,
            budget=budget,
            size=len(self.spans),
            chars=self.chars,
        )
        ids = self.register_evidence(
            spans, cursor=target.prefix.scope.cursor, count=count, budget=budget
        )
        step: Observation = {
            "tool": name,
            "term": target.term,
            "source": action.source,
            "ids": list(ids.values()),
        }
        if name == "relations":
            step["links"] = [
                {**{k: edge[k] for k in ("subject", "predicate", "object")}, "id": ids[span]}
                for edge in edges
                if (span := (edge["start"], edge["end"])) in ids
            ]
        self.observations.append(step)
        return step
