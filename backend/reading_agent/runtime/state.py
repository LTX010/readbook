"""Mutable state is owned by one model or fallback attempt."""

import asyncio
from copy import deepcopy
from time import monotonic

from ..contracts import (
    EvidenceGroup,
    Observation,
    QuestionTools,
    Rejected,
    ReviewResult,
    ToolAction,
)
from ..evidence.checks import direct, handoff
from ..evidence.checks.comparison import comparison
from ..evidence.pool import EvidencePool
from ..guardrails.actions import authorize, resolve
from ..guardrails.budget import MAX_CHARS, MAX_CITATIONS, MAX_QUOTES, MAX_STEPS, search_window
from ..guardrails.scope import check_before_send
from ..llm.schemas import TaskPlan
from ..observations import observer
from ..tasks.question import followup, needs_third_lookup, route
from ..telemetry import public_steps
from ..tools.registry import lookup
from .recall import search_candidates


class Session(EvidencePool):
    def __init__(self, tools: QuestionTools, question: str):
        self.tools = tools
        self.plan: TaskPlan | None = None
        self.replans = 0
        self.corrections_closed = False
        self.question = question
        self.cleaned_question = direct.clean(question)
        self.role = direct.role_query(self.cleaned_question)
        self.handoff = handoff.request(question)
        self.followup = followup(question)
        self.requires_third = bool(self.followup and needs_third_lookup(self.followup[2]))
        super().__init__(tools.prefix.scope, getattr(tools, "processing_version", None))
        self.event_proof = None
        self.coverage = ReviewResult("not_applicable")
        self.started = monotonic()
        self.deadline = None
        self.request_task = None
        self.observations: list[Observation] = []
        self.seen = set()

    def checkpoint(self, guard=None):
        # A synchronous tool or controlled adapter may not yield to asyncio.
        # Scope changes still take precedence over a coincident timeout.
        if guard is not None:
            guard.recheck()
        else:
            check_before_send()
        self.check_budget()

    def check_budget(self):
        # An adapter can catch cancellation and still produce a late response.
        if self.request_task is not None and self.request_task.cancelling():
            raise asyncio.CancelledError
        if self.deadline is not None and monotonic() >= self.deadline:
            raise TimeoutError

    def record_review(self, stage, result, *, action="", reason="", eligible=False):
        trace = observer.get()
        if trace is None:
            return
        event = {
            **result.feedback(),
            "stage": stage,
            "action": action,
            "reason": reason,
            "eligible": eligible,
            "remaining": self.remaining,
            "remaining_chars": MAX_CHARS - self.chars,
            "remaining_quotes": MAX_QUOTES - len(self.spans),
            "elapsed_ms": round((monotonic() - self.started) * 1000, 3),
            "groups": [
                {
                    "required_ids": g.required_ids,
                    "display_ids": g.display_ids,
                    "context_ids": g.context_ids,
                }
                for g in result.groups
            ],
        }
        trace.record_review(event)

    @property
    def remaining(self):
        if len(self.spans) >= MAX_QUOTES or self.chars >= MAX_CHARS:
            return 0
        return MAX_STEPS - len(self.observations)

    def quote(self, eid):
        a, b = self.spans[eid]
        return self.tools.prefix.text[a:b]

    def _context(self):
        return {
            "anchor": self.tools.term,
            "question": self.question,
            "remaining": self.remaining,
            "observations": deepcopy(self.observations),
            "evidence": {eid: self.quote(eid) for eid in self.spans},
            "reading_order": sorted(self.spans, key=self.spans.get),
        }

    def payload(self):
        return {
            **self._context(),
            "joint_candidates": [list(g.required_ids) for g in self.coverage.groups],
        }

    def expand_selection(self, ids, groups: dict[str, EvidenceGroup]):
        # Expand only explicitly selected groups. Do not add missing evidence.
        expanded = []
        displayed = 0
        for item in ids:
            if item in groups:
                group = groups[item]
                expanded.extend(group.required_ids)
                displayed += len(group.display_ids)
            else:
                expanded.append(item)
                displayed += 1
        if displayed > MAX_CITATIONS:
            raise Rejected("invalid_selection")
        return self.select(expanded, limit=MAX_QUOTES), set(expanded)

    def selection_payload(self):
        payload = self._context()
        groups = {f"G{i}": group for i, group in enumerate(self.coverage.groups, 1)}
        if groups:
            payload["joint_candidates"] = {key: list(g.required_ids) for key, g in groups.items()}
            payload["evidence_groups"] = {
                key: {
                    "required_ids": list(g.required_ids),
                    "context_ids": list(g.context_ids),
                    "display_ids": list(g.display_ids),
                }
                for key, g in groups.items()
            }
            payload["selectable_ids"] = [*groups, *self.spans]
        return payload, groups

    def trace(self):
        return public_steps(self.observations)

    def resolve(self, action):
        return resolve(self.tools, self.spans, action)

    def execute(self, action: ToolAction, *, single=False, relation_question=""):
        self.checkpoint()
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
        relation_hint = ""
        if name == "relations" and self.followup and not relation_question:
            if action.source:
                relation_question = self.followup[2]
            elif self.plan and target.term in self.followup[0]:
                # Use the first clause for ranking, not as a hard constraint.
                relation_hint = self.followup[0]
        spans = search_candidates(self, target, window) if name == "search" else None
        if spans is None:
            spans, edges = lookup(
                target,
                name,
                question=self.question,
                relation_question=relation_question,
                relation_hint=relation_hint,
                single=single,
                plain=plain,
                window=window,
            )
        else:
            edges = []
        proof = getattr(edges, "proof", None)
        if proof is not None and proof.outcome != "not_applicable":
            self.event_proof = proof
        self.checkpoint()
        if target.prefix.scope != self.scope:
            raise Rejected("invalid_action")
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
        step["outcome"] = "hit" if ids else "miss"
        outcome = getattr(edges, "outcome", None)
        if outcome is not None:
            step["outcome"] = outcome
        elif name == "memory" and not ids and not target.memory_ready():
            step["outcome"] = "not_ready"
        if name in {"relations", "memory"}:
            step["links"] = [
                {**{k: edge[k] for k in ("subject", "predicate", "object")}, "id": ids[span]}
                for edge in edges
                if (span := (edge["start"], edge["end"])) in ids
            ]
        self.observations.append(step)
        if trace := observer.get():
            hits = tuple(
                (
                    eid,
                    self.spans[eid],
                    self.evidence[eid].max_input_end,
                    tuple(sorted(self.evidence[eid].sources)),
                )
                for eid in step["ids"]
            )
            trace.step(name, action.source, hits, self.remaining, step.get("outcome"))
        self.checkpoint()
        return step
