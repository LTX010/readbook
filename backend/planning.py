"""A bounded, request-local workspace shared by the model and offline policy."""

import re
from dataclasses import dataclass

from .comparison import comparison
from .evidence import needs_explanation
from .inference import Action
from .joint import evidence_groups, prioritize_group
from .rules import ASK_SPEECH, FUTURE, SPEECH_MARKERS, VERBS

MAX_STEPS = 4
MAX_QUOTES = 8
MAX_CHARS = 2200

FIRST = re.compile("首次|第一次|初次|初登|最早")
PREVIOUS = re.compile("上次|上一次|最近|上一回|前一次|上回")
RELATION_VERB = re.compile(
    rf"(?P<HELP>{VERBS['HELP']}|帮了)|(?P<GIVE>{VERBS['GIVE']}|转交)|(?P<WITH>同行)"
)
RELATION = re.compile("关系|关联|来往|认识|" + RELATION_VERB.pattern)
FOLLOW = re.compile("对方|此人|这个人|那个人|的人|收信人|收到信的人|然后|接着|又|还")
COMPLEX = re.compile("为什么|为何|怎么|哪些|当时|发生|后来|之后|之前|然后|[，,；;]|[？?].+")


def route(question):
    if FUTURE.search(question) or re.search("会不会|后文|揭晓|接下来|未来|结尾", question):
        return "abstain"
    if followup(question):
        return "chain"
    if PREVIOUS.search(question):
        return "previous"
    if FIRST.search(question):
        return "first"
    # A relation alone cannot explain why or how many times it occurred.
    if needs_explanation(question):
        return "search"
    if RELATION.search(question):
        return "relations"
    return "search"


def needs_planning(intent, question):
    if intent == "abstain":
        return False
    if intent in {"first", "previous"}:
        return bool(COMPLEX.search(question) or RELATION.search(question))
    return True


def followup(question):
    """Recognize explicit two-hop questions without guessing arbitrary entities."""
    for join in FOLLOW.finditer(question):
        left, right = question[: join.start()], question[join.end() :]
        if not RELATION.search(left):
            continue
        if FIRST.search(right):
            return left, "first", right
        if PREVIOUS.search(right):
            return left, "previous", right
        if RELATION.search(right):
            return left, "relations", right
        if ASK_SPEECH.search(right):
            return left, "search", right
    return None


def relation_filter(term, question):
    """Return the requested predicate and whether the selected term receives the action."""
    verb = RELATION_VERB.search(question)
    if not verb:
        return None, None
    if verb.lastgroup == "WITH":
        return "WITH", None
    before, after = question[: verb.start()], question[verb.end() :]
    if "被" in before:
        patient, _, actor = before.rpartition("被")
        incoming = (
            term in patient
            or "谁" in actor
            or (term not in actor and bool(re.search("他|她|它|此人|对方", patient)))
        )
    elif term in before or term in after:
        # In “谁是陆桥帮助过的人”, the named subject outranks the opening 谁.
        incoming = term in after
    else:
        incoming = "谁" in before.removeprefix("谁是") or bool(
            re.match("(?:了|过)?(?:他|她|它|此人|对方)", after)
        )
    return verb.lastgroup, incoming


def partners(step):
    """Yield only endpoints actually observed on matching relation edges."""
    for link in step["links"]:
        if link["predicate"] == "SELF_ID":
            continue
        outgoing = link["subject"] == step["term"]
        yield link["object" if outgoing else "subject"], link["id"]


def trace_relations(session):
    left, tool, right = followup(session.question)
    sequential = re.search("又|接着|然后|后来|之后|转交", session.question)
    first = session.execute(Action(tool="relations"), relation_question=left)
    tried = {session.tools.term}
    for partner, source in partners(first):
        if not session.remaining:
            break
        if partner in tried:
            continue
        tried.add(partner)
        step = session.execute(
            Action(tool=tool, source=source, term=partner), relation_question=right
        )
        if tool == "relations":
            found = None
            for other, eid in partners(step):
                if other == session.tools.term:
                    continue
                if sequential and session.spans[eid][0] <= session.spans[source][0]:
                    continue
                found = eid
                break
        elif tool == "search":
            cues = [partner + marker for marker in SPEECH_MARKERS]
            found = next(
                (eid for eid in step["ids"] if any(cue in session.quote(eid) for cue in cues)),
                None,
            )
        else:
            found = next(iter(step["ids"]), None)
        if found:
            return session.select(list(dict.fromkeys([source, found])))
    return []


class Rejected(ValueError):
    """An untrusted planner tried an invalid action."""


@dataclass(frozen=True)
class Span:
    start: int
    end: int


class Session:
    def __init__(self, tools, question):
        self.tools = tools
        self.question = question
        self.spans = {}
        self.observations = []
        self.seen = set()
        self.chars = 0

    @property
    def remaining(self):
        if len(self.spans) >= MAX_QUOTES or self.chars >= MAX_CHARS:
            return 0
        return MAX_STEPS - len(self.observations)

    def quote(self, eid):
        a, b = self.spans[eid]
        return self.tools.prefix.text[a:b]

    def payload(self):
        return {
            "anchor": self.tools.term,
            "question": self.question,
            "remaining": self.remaining,
            "observations": self.observations.copy(),
            "evidence": {eid: self.quote(eid) for eid in self.spans},
            "reading_order": sorted(self.spans, key=self.spans.get),
            "joint_candidates": evidence_groups(self) if self.spans else [],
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

    def select_model(self, ids, groups):
        # Only an explicit group ID authorizes expansion. Apply the normal
        # limit and duplicate checks to the underlying quotations as well.
        expanded = [eid for item in ids for eid in groups.get(item, (item,))]
        spans = self.select(expanded)
        selected = set(expanded)
        for group in groups.values():
            if selected.intersection(group) and not selected.issuperset(group):
                return []
        return spans

    def trace(self):
        # Public trace omits arguments, raw model output and unselected quotes.
        return [{k: step[k] for k in ("tool", "source", "ids")} for step in self.observations]

    def resolve(self, action):
        # Echoing the anchor must keep its original position, even for previous.
        if not action.source and action.term in ("", self.tools.term):
            return self.tools
        if (
            action.source not in self.spans
            or not action.term
            or any(c.isspace() for c in action.term)
        ):
            raise Rejected("invalid_action")
        a, b = self.spans[action.source]
        pos = self.tools.prefix.text.find(action.term, a, b)
        if pos < 0:
            raise Rejected("invalid_action")
        return self.tools.focus(Span(pos, pos + len(action.term)))

    def execute(self, action: Action, *, single=False, relation_question=""):
        if not self.remaining:
            raise Rejected("budget")
        target = self.resolve(action)
        name = action.tool
        key = (name, target.term, target.sel.start if name == "previous" else None)
        if key in self.seen:
            raise Rejected("duplicate")
        self.seen.add(key)

        # Reserve room for a follow-up, without reducing single-lookup recall.
        count = MAX_QUOTES - len(self.spans)
        budget = MAX_CHARS - self.chars
        plain = (
            not single
            and not self.observations
            and name == "search"
            and route(self.question) == "search"
            and not comparison(self.question)
        )
        if not single and not self.observations:
            # Plain searches may need both a statement and its attribution.
            # Leave two slots and a quarter of the text budget for a follow-up.
            if plain:
                count, budget = count * 3 // 4, budget * 3 // 4
            else:
                count, budget = count // 2, budget // 2
        edges = []
        if plain:
            hits = target.search(self.question, MAX_QUOTES, MAX_CHARS)
            spans = prioritize_group(target.term, self.question, target.prefix.text, hits)
        elif name == "search":
            # A follow-up often rediscovers its source. Allow for known passages
            # while retrieving, then charge only new IDs against the budget below.
            spans = target.search(self.question, count + len(self.spans), budget + self.chars)
        elif name == "relations":
            predicate, incoming = relation_filter(target.term, relation_question)
            edges = target.relations(prioritize=single, predicate=predicate, incoming=incoming)
            spans = [(e["start"], e["end"]) for e in edges]
        elif name in {"first", "previous"}:
            hit = target.mentions()[name]
            span = target.context(hit["start"], hit["end"], complete=not single) if hit else None
            spans = [span] if span else []
        else:
            raise Rejected("invalid_action")

        ids = {}
        known = {span: eid for eid, span in self.spans.items()}
        for a, b in spans:
            if not 0 <= a < b <= target.prefix.scope.cursor:
                raise Rejected("invalid_action")
            if (a, b) not in known:
                if not count or b - a > budget:
                    continue
                eid = f"E{len(self.spans) + 1}"
                self.spans[eid] = (a, b)
                known[a, b] = eid
                self.chars += b - a
                budget -= b - a
                count -= 1
            ids[a, b] = known[a, b]

        step = {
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

    def select(self, ids):
        if len(ids) > 3 or len(ids) != len(set(ids)) or not set(ids) <= self.spans.keys():
            raise Rejected("invalid_selection")
        return [self.spans[eid] for eid in ids]
