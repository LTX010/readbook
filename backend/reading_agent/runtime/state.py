"""Mutable state is owned by one model or fallback attempt."""

from ..contracts import Observation, QuestionTools, ReadAction, Rejected, ToolAction
from ..evidence.checks import handoff
from ..evidence.checks.comparison import comparison
from ..evidence.checks.joint import evidence_groups
from ..evidence.pool import EvidencePool
from ..guardrails.actions import authorize, resolve
from ..guardrails.budget import MAX_CHARS, MAX_QUOTES, MAX_STEPS, search_window
from ..llm.schemas import TaskPlan
from ..tasks.question import followup, needs_third_lookup, route
from ..telemetry import public_steps
from ..tools.registry import lookup
from .reflection import review_selection


class Session(EvidencePool):
    def __init__(self, tools: QuestionTools, question: str):
        self.tools = tools
        self.plan: TaskPlan | None = None
        self.replans = 0
        self.question = question
        self.handoff = handoff.request(question)
        self.followup = followup(question)
        self.requires_third = bool(self.followup and needs_third_lookup(self.followup[2]))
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

    def select_model(self, ids, groups):
        # Only an explicit group ID authorizes expansion. Apply the normal
        # limit and duplicate checks to the underlying quotations as well.
        expanded = [eid for item in ids for eid in groups.get(item, (item,))]
        spans = self.select(expanded)
        review = review_selection(set(expanded), groups)
        return spans if review.code == "complete" else []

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
        return public_steps(self.observations)

    def resolve(self, action):
        return resolve(self.tools, self.spans, action)

    def execute(self, action: ReadAction, *, single=False, relation_question=""):
        if not self.remaining:
            raise Rejected("budget")
        target = self.resolve(action)
        name = action.tool
        authorize(action, target, self.seen)

        plain = (
            self.plan is None
            and not single
            and not self.observations
            and name == "search"
            and route(self.question) == "search"
            and not comparison(self.question)
        )

        window = search_window(
            size=len(self.spans),
            chars=self.chars,
            steps=len(self.observations),
            single=single,
            plain=plain,
            reserve_third=(
                len(self.plan.goals) > 2 if self.plan else needs_third_lookup(self.question)
            ),
        )
        if name == "relations" and not relation_question and not isinstance(action, ToolAction):
            plan = self.followup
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
            window=window,
        )
        ids = self.register_evidence(
            spans,
            cursor=target.prefix.scope.cursor,
            count=window.slots,
            budget=window.chars,
            action=action,
            edges=edges,
            text=target.prefix.text,
        )
        step: Observation = {
            "tool": name,
            "term": target.term,
            "source": action.source,
            "ids": list(ids.values()),
        }
        if isinstance(action, ToolAction):
            step["outcome"] = "hit" if ids else "miss"
            if name == "memory" and not ids and not target.memory_ready():
                step["outcome"] = "not_ready"
        if name in {"relations", "memory"}:
            step["links"] = [
                {**{k: edge[k] for k in ("subject", "predicate", "object")}, "id": ids[span]}
                for edge in edges
                if (span := (edge["start"], edge["end"])) in ids
            ]
        self.observations.append(step)
        return step
