"""A bounded, request-local workspace shared by the model and offline policy."""

import re
from dataclasses import dataclass

from . import handoff, query, reasoning, traversal
from .comparison import comparison
from .evidence import ACTION, needs_explanation, statements
from .inference import Action
from .joins import normalize_item, secondary_clue, supports_action, transfer_item
from .joint import evidence_groups, prioritize_group
from .rules import ASK_SPEECH, DENY, FUTURE, SPEECH_MARKERS, VERBS, label, literal_links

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
    # A relation edge alone cannot establish who reported the transfer.
    if reasoning.TRANSFER_REPORT.fullmatch(question.strip().rstrip("？?")):
        return "search"
    if handoff.request(question) or followup(question):
        return "chain"
    # A second action needs its own support. Role questions, however, can be
    # answered by one explicit statement of both roles.
    second = re.search(
        r"(?:谁|哪位).*?[，,；;？?].*?(?:什么|谁|哪|几|多久|何时|为何|何处|如何|怎么|多少|是否|有没有)",
        question,
    )
    if second and RELATION_VERB.search(question):
        return "abstain"
    # A time word may modify the thing asked about, not a mention lookup.
    if comparison(question) or re.search(
        "哪年|哪一年|哪天|几月|相隔|相差|早几|晚几|实际.*日期|[报开喊出]价多少", question
    ):
        return "search"
    if PREVIOUS.search(question):
        return "previous"
    if FIRST.search(question):
        return "first"
    # A relation alone cannot explain why or how many times it occurred.
    if needs_explanation(question) or re.search(
        "亲属关系|师生关系|什么关系|有(?:什么|何)帮助|最终的?目的|谁借给|谁寄.*给|收到的.*谁赠",
        question,
    ):
        return "search"
    if RELATION.search(question):
        return "abstain" if second else "relations"
    return "search"


def needs_planning(intent, question):
    if intent == "abstain":
        return False
    if intent in {"first", "previous"}:
        return bool(COMPLEX.search(question) or RELATION.search(question))
    return True


def needs_third_lookup(question):
    return bool(
        re.search("以什么名字|以什么化名|用什么名字", question)
        or (re.search("几点|何时", question) and re.search("要求|通知|指示|命令|提醒", question))
    )


def followup(question):
    """Recognize explicit follow-ups without guessing arbitrary entities."""
    for join in FOLLOW.finditer(question):
        left, right = question[: join.start()], question[join.end() :]
        if not RELATION.search(left):
            continue
        if needs_third_lookup(right):
            return left, "search", right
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


TRANSFER = re.compile(rf"[把将]([\w·]{{1,12}}?)(?:{VERBS['GIVE']})")


def transferred(text):
    match = TRANSFER.search(text)
    if not match:
        return None
    return normalize_item(match[1])


def matches_transfer(question, text, subject, recipient):
    requested = transferred(question)
    if not requested or requested in {"它", "他", "她"}:
        return True
    actual = transfer_item(text, subject, recipient)
    if not actual or not actual.endswith(requested):
        return False
    # A question may omit a possessor or color. Keep the original item for
    # comparing handoffs, so e.g. a red ticket cannot become a blue one.
    modifier = actual.removesuffix(requested)
    return (
        not modifier
        or modifier.endswith("的")
        or bool(re.fullmatch("[红橙黄绿青蓝紫白黑灰粉棕褐金银]色?", modifier))
    )


def relation_evidence(session, spans):
    """A model may select a search quote instead of using the relations tool."""
    question = session.question
    term = session.tools.term
    predicate, incoming = relation_filter(term, question)
    text = session.tools.prefix.text
    links = [
        (edge["subject"], edge["predicate"], edge["object"], session.spans[edge["id"]])
        for step in session.observations
        if step["term"] == term
        for edge in step.get("links", [])
    ]
    links.extend(
        (sub, pred, obj, (a, b)) for sub, pred, obj, a, b in literal_links(text, spans, term)
    )
    valid = {
        span
        for sub, pred, obj, span in links
        if (not predicate or pred == predicate)
        and (incoming is None or (sub != term) == incoming)
        and (pred != "GIVE" or matches_transfer(question, text[slice(*span)], sub, obj))
    }
    return [span for span in spans if span in valid]


def partners(step):
    """Yield only endpoints actually observed on matching relation edges."""
    for link in step["links"]:
        if link["predicate"] == "SELF_ID":
            continue
        outgoing = link["subject"] == step["term"]
        yield link["object" if outgoing else "subject"], link["id"]


def _third_span(session, allowed, right, person, eid):
    clue = secondary_clue(right, person, session.quote(eid))
    if not clue:
        return None
    for step in session.observations:
        if (step["source"], step["term"], step["tool"]) != (eid, clue, "search"):
            continue
        for rid in step["ids"]:
            span = session.spans[rid]
            if (
                span in allowed
                and span[0] > session.spans[eid][0]
                and supports_action(right, clue, session.quote(rid))
            ):
                return span
    return None


def chain_evidence(session, spans):
    """Accept only selected paths whose follow-ups cite the preceding evidence ID."""
    if session.handoff:
        return handoff.evidence(session, session.handoff, spans)
    left, tool, right = followup(session.question)
    sequential = re.search("又|接着|然后|后来|之后|转交", session.question)
    allowed = set(spans)
    roots = {
        (partner, source)
        for step in session.observations
        if step["tool"] == "relations" and not step["source"]
        for partner, source in partners(step)
        if session.spans[source] in allowed
    }
    for step in session.observations:
        person, source = step["term"], step["source"]
        if step["tool"] != tool or (person, source) not in roots:
            continue
        start = session.spans[source]
        if tool == "relations":
            targets = [(other, eid) for other, eid in partners(step) if other != session.tools.term]
        else:
            targets = [(None, eid) for eid in step["ids"]]
        for other, eid in targets:
            end = session.spans[eid]
            if end not in allowed or (sequential and end[0] <= start[0]):
                continue
            if (
                tool == "relations"
                and relation_filter(session.tools.term, left) == ("GIVE", False)
                and relation_filter(person, right) == ("GIVE", False)
            ):
                item = transfer_item(session.quote(source), session.tools.term, person)
                if (
                    end <= start
                    or not item
                    or transfer_item(session.quote(eid), person, other) != item
                ):
                    continue
            if tool == "search":
                if needs_third_lookup(right):
                    last = _third_span(session, allowed, right, person, eid)
                    if last and start != end and start != last:
                        return [start, end, last]
                    continue
                if not any(person + cue in session.quote(eid) for cue in SPEECH_MARKERS):
                    continue
            return list(dict.fromkeys([start, end]))
    return []


def trace_relations(session):
    if session.handoff:
        return handoff.trace(session, session.handoff)
    left, tool, right = followup(session.question)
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
        if tool == "search" and needs_third_lookup(right):
            for eid in step["ids"]:
                clue = secondary_clue(right, partner, session.quote(eid))
                if session.remaining and clue and clue not in tried:
                    tried.add(clue)
                    session.execute(Action(tool="search", source=eid, term=clue))
                    break
        path = chain_evidence(session, session.spans.values())
        if path:
            return path
    return []


class Rejected(ValueError):
    """An untrusted planner tried an invalid action."""


@dataclass(frozen=True)
class Span:
    start: int
    end: int


def question_subject(question):
    """Use an explicit reference in the question, never a name guessed by the model."""
    question = re.sub(r"^(?:请问|还记得|前面|前文|之前|当时)[，, ]*", "", question.strip())
    # A reported opinion may be about someone else. Keep its full set of
    # clues instead of using the speaker as the subject of an embedded event.
    if re.match(
        r"(?:按|据|根据)[\w·]{2,12}的说法|[\w·]{2,12}?(?:说的|推测|猜测|怀疑)\w",
        question,
    ):
        return None
    # A source, a recipient or a named object can also anchor the first lookup.
    for pattern in (
        r"^(?:据|按|根据)([\w·]{2,12}?)(?:所知|自述|的(?:介绍|解释)|说[，,])",
        rf"^谁(?:{VERBS['HELP']}|和|与|跟)了?([\w·]{{2,12}}?)(?:同行|一起|呢)?[？?]?$",
        r"^(?:施展|使用|施放|发动|启动)([\w·]{2,12}?)(?:的人|时|要|会)",
        r"^(?:竞拍|拍卖)([\w·]{2,16}?)时[，,]",
        r"^(?:这|那)(?:些|几个|几种)\w{0,6}?(?:为什么|为何)?被(?:合称|统称)(?:为|作)([\w·]{2,16})[？?]?$",
        r"^([\w·]{2,12}?)(?:里|中|内)(?=\w{2,16}的\w{2,12}(?:有什么用|有何用途|有什么作用))",
    ):
        if match := re.search(pattern, question):
            return match[1]
    if question.startswith(("谁", "哪位", "什么", "那封", "这封", "这几", "那几")):
        return None
    # In “木盒放在哪里” the storage verb is not part of the object name.
    stored = re.fullmatch(
        r"([^\W把将]{2,16}?)(?:放|藏|存|摆|搁)在(?:哪[里儿]|何处)[？?]?", question
    )
    if stored:
        return stored[1]
    match = re.match(
        rf"([\w·]{{1,24}}?)(?=把|将|被|{VERBS['HELP']}|和|与|跟|的|是|在|对|从|关于|"
        r"首次|第一次|最早|上次|上一次|最近|测出|测得|测试|测验|自称|说|表示|"
        r"认为|宣布|怎么|怎样|有什么|有哪些|位于|奉行|遵循|信奉|这位|这名|修炼到|练到)",
        question,
    )
    if not match or match[1] in {"他", "她", "它", "我", "对方", "这个人", "那个人", "关于"}:
        return None
    return match[1]


def direct_tools(tools, question, intent):
    """Bind a literal question subject inside the same authorized snapshot."""
    if intent == "abstain":
        return tools, intent
    task = handoff.request(question) if intent == "chain" else None
    if not task and query.requires_search(question):
        intent = "search"
    text = tools.prefix.text
    subject = (
        task.subject(text) if task else query.topic(question, text, question_subject(question))
    )
    if subject:
        start = tools.prefix.text.rfind(subject)
        if start >= 0:
            return tools.focus(Span(start, start + len(subject))), intent
    if not tools.prefix.text or intent in {"first", "previous", "chain"}:
        return tools, "abstain"
    # Without a named endpoint only a search can start the plan.
    return tools, "search"


def unbound_evidence(session, spans):
    """Object-led questions lack a named actor. Check the original search and roles."""
    roots = {
        session.spans[eid]
        for step in session.observations
        if not step["source"] and step["tool"] == "search"
        for eid in step["ids"]
    }
    spans = [span for span in spans if span in roots]
    question = session.question
    text = session.tools.prefix.text
    verb = re.search(VERBS["GIVE"], question)
    if not verb:
        action = ACTION.search(question)
        if not action:
            return spans
        return [
            span
            for span in spans
            if any(
                action[0] in line and not DENY.search(line) and label(line) == "QUOTE"
                for line in statements(text[slice(*span)])
            )
        ]
    before = question[: verb.start()].removesuffix("当时")
    after = question[verb.end() :].removeprefix("了").strip("？?呢啊")
    # “纸舟交给谁” omits 把. “谁把纸舟交给林安” names the recipient.
    if not transferred(question) and before not in {"", "谁"}:
        question = "把" + before + question[verb.start() :]
    valid = {
        (a, b)
        for sub, pred, obj, a, b in literal_links(text, spans)
        if pred == "GIVE"
        and after in {"", "谁", "哪位", obj}
        and matches_transfer(question, text[a:b], sub, obj)
    }
    return [span for span in spans if span in valid]


class Session:
    def __init__(self, tools, question, *, original=None, intent=None):
        self.tools = tools
        self.original = original
        self.is_search = intent == "search"
        self.direct_search = original is not None and self.is_search
        self.inquiry = traversal.inquiry(question) if self.is_search else None
        self.request = traversal.parse(tools.term, question) if self.direct_search else None
        self.question = question
        self.handoff = handoff.request(question)
        self.spans = {}
        self.observations = []
        self.seen = set()
        self.chars = 0

    @property
    def can_follow(self):
        return self.direct_search or self.inquiry is not None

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
            path = traversal.proof(self) if self.is_search else None
            if path and len(path) > 1:
                by_span = {span: eid for eid, span in self.spans.items()}
                groups = [[by_span[span] for span in path]]
            elif path is None:
                groups = evidence_groups(self)
        return {
            "anchor": self.tools.term,
            "question": self.original or self.question,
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
        if target.sel is None and name != "search":
            raise Rejected("invalid_action")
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
        if not single and (
            not self.observations
            or (
                len(self.observations) == 1
                and needs_third_lookup(self.question)
                and count > 1
                and budget > 1
            )
        ):
            # Plain searches may need both a statement and its attribution.
            # Leave two slots and a quarter of the text budget for a follow-up.
            if plain:
                count, budget = count * 3 // 4, budget * 3 // 4
            else:
                count, budget = count // 2, budget // 2
        edges = []
        search = self.question
        if self.direct_search and name == "search" and not comparison(self.question):
            source = self.quote(action.source) if action.source else ""
            search = query.expand(self.question, target.term, self.tools.term, source)
        indexed = traversal.indexed(self, target, action.source) if name == "search" else None
        if indexed is not None:
            spans = indexed
        elif plain:
            hits = target.search(search, MAX_QUOTES, MAX_CHARS)
            spans = prioritize_group(target.term, self.question, target.prefix.text, hits)
        elif name == "search":
            # A follow-up often rediscovers its source. Allow for known passages
            # while retrieving, then charge only new IDs against the budget below.
            spans = target.search(search, count + len(self.spans), budget + self.chars)
        elif name == "relations":
            if not relation_question:
                plan = followup(self.question)
                if plan:
                    relation_question = plan[2] if action.source else plan[0]
                elif route(self.question) == "relations":
                    relation_question = self.question
            predicate, incoming = relation_filter(target.term, relation_question)
            edges = target.relations(
                prioritize=single,
                predicate=predicate,
                incoming=incoming,
                question=relation_question,
                exchange=query.EXCHANGE.fullmatch(relation_question) if self.original else None,
            )
            spans = [(e["start"], e["end"]) for e in edges]
        elif name in {"first", "previous"}:
            hit = target.mentions()[name]
            span = target.context(hit["start"], hit["end"], complete=not single) if hit else None
            spans = [span] if span else []
        else:
            raise Rejected("invalid_action")

        if self.can_follow and name == "search":
            spans, count, budget = traversal.reserve(self, target, spans, count, budget)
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
