"""Mutable state is owned by one model or fallback attempt."""

from copy import deepcopy
from dataclasses import asdict
from functools import cached_property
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
from ..guardrails.budget import (
    MAX_CHARS,
    MAX_CITATIONS,
    MAX_QUOTES,
    MAX_REPLANS,
    MAX_STEPS,
    CorrectionSettings,
    search_window,
)
from ..guardrails.scope import check_before_send
from ..language import VERBS
from ..llm.schemas import TaskPlan
from ..observations import observer
from ..tasks.question import followup, needs_third_lookup, route
from ..telemetry import public_steps
from ..tools.registry import lookup
from .recall import offline_candidates


class Session(EvidencePool):
    def __init__(self, tools: QuestionTools, question: str):
        self.tools = tools
        self.plan: TaskPlan | None = None
        self.corrections = CorrectionSettings.current()
        self.replans = 0
        self.review_gap = None
        self.corrections_closed = False
        self._conflicts: dict[str, set[tuple[int, int]]] = {}
        self.question = question
        super().__init__(tools.prefix.scope, getattr(tools, "processing_version", None))
        self.event_proof = None
        self.coverage = ReviewResult("not_applicable")
        self.started = monotonic()
        self.deadline = None
        self.observations: list[Observation] = []
        self.search_hints: dict[int, tuple[str, ...]] = {}
        self.search_events = {}
        self.seen = set()

    # Offline rules and the relation tool use these on demand. Constructing
    # a session must not infer a subject or influence the planner's choices.
    @cached_property
    def cleaned_question(self):
        return direct.clean(self.question)

    @cached_property
    def role(self):
        return direct.role_query(self.cleaned_question)

    @cached_property
    def handoff(self):
        return handoff.request(self.question)

    @cached_property
    def followup(self):
        return followup(self.question)

    @cached_property
    def requires_third(self):
        return bool(self.followup and needs_third_lookup(self.followup[2]))

    def checkpoint(self, guard=None):
        # A synchronous tool or controlled adapter may not yield to asyncio.
        # Scope changes still take precedence over a coincident timeout.
        if guard is not None:
            guard.recheck()
        else:
            check_before_send()
        if self.deadline is not None and monotonic() >= self.deadline:
            raise TimeoutError

    @property
    def can_correct(self):
        return not self.corrections_closed and self.replans < MAX_REPLANS

    def spend_correction(self, guard=None):
        # All recovery paths reserve the same slot before any further model call.
        self.checkpoint(guard)
        if not self.can_correct:
            raise Rejected("budget")
        self.replans += 1

    def record_review(self, stage, result, *, action="", reason="", eligible=False, goal=None):
        trace = observer.get()
        if trace is None:
            return
        event = {
            **result.feedback(),
            "stage": stage,
            "goal": goal,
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
    def incomplete_context(self):
        # The per-step window can omit a passage that a later lookup registers.
        # Check every affected anchor against the full pool, including overflow.
        return any(
            len(spans) < 2 or not spans.issubset(self.spans.values())
            for spans in self._conflicts.values()
        )

    @property
    def remaining(self):
        if len(self.spans) >= MAX_QUOTES or self.chars >= MAX_CHARS:
            return 0
        return MAX_STEPS - len(self.observations)

    def quote(self, eid):
        a, b = self.spans[eid]
        return self.tools.prefix.text[a:b]

    def _context(self):
        if not self.within_scope(self.spans.values(), self.scope.cursor):
            raise Rejected("invalid_source")
        return {
            **(
                {"verification_issues": [asdict(issue) for issue in self.coverage.issues]}
                if self.coverage.issues and self.corrections.replan_feedback
                else {}
            ),
            **({"review_gap": self.review_gap.copy()} if self.review_gap else {}),
            "origins": {
                eid: [list(o.dependencies) for o in self.visible_origins(eid, self.scope.cursor)]
                for eid in self.spans
            },
            "incomplete_context": self.incomplete_context,
            "anchor": self.tools.term,
            "question": self.question,
            "remaining": self.remaining,
            "remaining_chars": MAX_CHARS - self.chars,
            "remaining_quotes": MAX_QUOTES - len(self.spans),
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
        if any(item in groups for item in ids):
            if len(ids) != 1:
                raise Rejected("invalid_selection")
            ids = groups[ids[0]].required_ids
        spans = self.select(ids, limit=MAX_QUOTES)
        chosen = set(ids)
        if len(chosen) > MAX_CITATIONS and not any(
            chosen <= set(group.required_ids) and len(group.display_ids) <= MAX_CITATIONS
            for group in groups.values()
        ):
            raise Rejected("invalid_selection")
        return spans, chosen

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

    def execute(self, action: ToolAction, *, single=False, relation_question="", goal=None):
        self.checkpoint()
        if not self.remaining:
            raise Rejected("budget")
        target = self.resolve(action)
        name = action.tool
        for_model = self.plan is not None
        authorize(action, target, self.seen, root=self.tools if for_model else None)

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
        if name == "relations" and action.source and self.followup and not relation_question:
            relation_question = self.followup[2]
        spans = (
            offline_candidates(self, target, window) if name == "search" and not for_model else None
        )
        if spans is None:
            spans, edges = lookup(
                target,
                name,
                question=self.question,
                relation_question=relation_question,
                single=single,
                plain=plain,
                window=window,
                for_model=for_model,
                query_terms=action.query_terms,
                search_events=self.search_events,
            )
        else:
            edges = []
        proof = getattr(edges, "proof", None)
        if proof is not None and proof.outcome != "not_applicable":
            self.event_proof = proof
        self.checkpoint()
        if self.plan is not None and getattr(edges, "outcome", None) == "error":
            raise Rejected("invalid_source")
        if target.prefix.scope != self.scope:
            raise Rejected("invalid_action")
        previous = set(self.spans)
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
        if for_model:
            if goal is not None:
                step["goal"] = goal
            step["new_ids"] = [eid for eid in step["ids"] if eid not in previous]
            if name == "search":
                step["rewritten"] = bool(action.query_terms)
                if action.query_terms:
                    # Recall prior hints only for subsequent planning, never as evidence.
                    self.search_hints[len(self.observations)] = tuple(action.query_terms)
        step["outcome"] = "hit" if ids else "miss"
        outcome = getattr(edges, "outcome", None)
        if outcome is not None and not (
            for_model and name == "search" and outcome in {"hit", "miss"}
        ):
            step["outcome"] = outcome
        elif name == "memory" and not ids and not target.memory_ready():
            step["outcome"] = "not_ready"
        if for_model and outcome == "conflict":
            # Text hits merged into search do not prove either side of a conflict.
            self._conflicts.setdefault(target.term, set()).update(proof.spans if proof else ())
        if name in {"relations", "memory"} and outcome != "conflict":
            step["links"] = []
            for edge in edges:
                eid = ids.get((edge["start"], edge["end"]))
                if not eid:
                    continue
                # Indexed event proofs have already been checked against their
                # source. Ordinary relation rows must also be literal before send.
                if self.plan is not None and proof is None:
                    line = self.quote(eid)
                    if edge.get("predicate") not in VERBS or any(
                        not isinstance(edge.get(k), str) or not edge[k] or edge[k] not in line
                        for k in ("subject", "object")
                    ):
                        raise Rejected("invalid_source")
                step["links"].append(
                    {"id": eid, **{k: edge[k] for k in ("subject", "predicate", "object")}}
                )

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
            trace.step(
                name,
                action.source,
                hits,
                self.remaining,
                step.get("outcome"),
                bool(action.query_terms),
            )
        self.checkpoint()
        return step
