"""Follow literal, visible links without crossing the reading cursor."""

import re
from dataclasses import dataclass

from . import claims, ownership, query, reasoning, speech
from .comparison import TIME, comparison
from .discourse import NAME_FIELD, Span
from .grounding import bundle
from .inference import Action
from .joins import ALIAS, TRANSFER, normalize_item, owns_alias
from .references import NAME, PRONOUN, ROLE, SIBLINGS, TITLES, certain, role_terms, touching, unique
from .rules import DENY, label

UNNAMED = {
    "他",
    "她",
    "它",
    "自己",
    "对方",
    "他人",
    "旁人",
    "众人",
    "大家",
    "同学",
    "别人",
    "某人",
    "一个人",
    "同一人",
    "谁",
    "不详",
    "未知",
}
INDEFINITE = re.compile(r"谁|某|自己|本人|^[他她它我你]们?(?:的|$)|^(?:这|那|一)(?:位|个|些|名)人")
DESCRIPTION = re.compile(
    r"^(?:[一这那]?[个位]|[一这那]名)|(?:的|岁|岁了|教师|教员|实习生)$|"
    r"^(?:[男女](?:人|性)?|好人|坏人|年轻人|老人|孩子|成年人|陌生人)$"
)
TITLE = re.compile(rf"(?:{'|'.join(TITLES)}|先生|女士|小姐|同学)$")
UNRESOLVED_ITEM = re.compile(
    r"(?:[他她它]们?|前者|后者|什么|某物|[这那一某该]?[件个些种样份]?(?:东西|物品|物件)|"
    r"[这那某](?:个|些|件|样|种|份|一个|一样)?)"
)
ALIAS_ROLE = re.compile(rf"^(?:用|以)(?:自己的|其)?({query.LABEL})")
ROLE_STEP = re.compile(rf"^(?:过去|以前|曾经)?的({query.LINK_ROLE}|{ROLE}|{query.LABEL})")
DELIVERY = re.compile(rf"(?:曾经|曾|以前)?[把将]({query.ITEM})({query.GIVE}|给)了?(?:谁|哪位)")
HELP = re.compile(rf"(?:曾经|曾|以前)?({query.HELP})过?了?(?:谁|哪位)")
TEACH = re.compile(rf"(?:^|[，。；])({NAME})(?:曾经|曾|以前)?教过?([\w·]{{2,12}})")
LESSON = re.compile(
    r"^(?:如何|怎样|学习|练习|[演绘读写画唱跳弹踢下学练做游骑打说]\w$|\w[学文语理史术法]$)"
)
CALL = re.compile(rf"({NAME})(?:喊|叫|唤)了?一?声?({ROLE})[，。]([他她])")
UNIT = re.compile(r"一[张幅本份件个枚封把台]([\w·]{2,10})(?=[，。；！]|$)")
CONTAINER = re.compile(r"^([\w·]{1,8})上(画|写|刻)了?什么.*(?:装|放|里面|里边|内部)")
GROUP = re.compile(r"(?:分给|发给|归)了?两(?:位|名|个)([\w·]{2,8})(?=[。，；！]|$)")


@dataclass(frozen=True)
class Request:
    """A short possessive phrase ending in a checkable predicate."""

    roles: tuple[str, ...]
    verb: str
    item: str = ""
    incoming: bool = False


def named(term):
    return bool(term and term not in UNNAMED and not INDEFINITE.search(term))


def predicate(verb):
    return {"救": "救了", "救过": "救了", "帮了": "帮助", "帮过": "帮助"}.get(verb, verb)


def parse(term, q):
    if m := query.INCOMING.fullmatch(q):
        roles = tuple(m["roles"][1:].split("的"))
        item = m["item"] or ""
        return Request(
            roles, m["give"] or predicate(m["help"]), normalize_item(item) or item, incoming=True
        )
    if m := query.ASK_ROLE.fullmatch(q):
        return Request((m[2],), "identity")
    if not term or not q.startswith(term):
        return None
    tail = q[len(term) :]
    steps = []
    for _ in range(2):
        m = ROLE_STEP.match(tail) or ALIAS_ROLE.match(tail)
        if not m:
            break
        steps.append(m[1])
        tail = tail[m.end() :]
    if not steps:
        return None
    if len(steps) == 1 and re.fullmatch(NAME_FIELD, steps[0]):
        # A name can be given by the next speaker. The owner-role index
        # only accepts a definition on a single line.
        return None
    if tail in {"是谁", "叫什么", "叫什么名字"} or (
        tail == "是什么" and re.fullmatch(query.LABEL, steps[-1])
    ):
        return Request(tuple(steps), "identity")
    if m := DELIVERY.fullmatch(tail):
        return Request(tuple(steps), m[2], normalize_item(m[1]) or m[1])
    if m := HELP.fullmatch(tail):
        return Request(tuple(steps), predicate(m[1]))
    return None


def bindings(who, role, line):
    """Extract explicit definitions. A mention, guess or reversed edge is insufficient."""
    if re.fullmatch(query.LABEL, role):
        if label(line) in {"QUOTE", "SELF_REPORT"} and not DENY.search(line):
            for m in ALIAS.finditer(line):
                if m[0].startswith(role) and owns_alias(who, line[: m.start()]):
                    yield m[1]
        return
    if who and certain(line):
        for person in people(who, role, line):
            # The copula also introduces attributes and job descriptions.
            if named(person) and not DESCRIPTION.search(person) and not TITLE.fullmatch(person):
                yield person


def people(who, role, line):
    if not re.fullmatch(ROLE, role):
        owner, kind = re.escape(who), re.escape(role)
        definition = rf"(?:^|[，。；])(?:({NAME})是{owner}的{kind}|{owner}的{kind}是({NAME}))(?=[，。；！]|$)"
        for match in re.finditer(definition, line):
            yield match[1] or match[2]
        return
    for owner, kind, name in role_terms(line):
        if kind == role and (owner == who or owner in {title + who for title in TITLES}):
            yield name
    if role in ("老师", "师父", "师傅"):
        for m in TEACH.finditer(line):
            # Do not consume the last character of a longer name as a lesson.
            if not m[2].startswith(who) or DENY.search(m[0]):
                continue
            lesson = m[2][len(who) :]
            if not lesson or LESSON.match(lesson):
                yield m[1]


def action(request, endpoint, line):
    if request.verb == "identity" or not certain(line) or DENY.search(line):
        return False

    def matches(left, right):
        actor, person = (right, left) if request.incoming else (left, right)
        return actor == endpoint and named(person) and person != actor

    if not request.item:
        verb = {"帮助": "帮助[过了]?|帮[了过]", "救了": "救[了过]"}.get(
            request.verb, request.verb + "过?了?"
        )
        pattern = rf"(?:^|[，。；])({NAME})(?:曾经|曾|以前)?(?:{verb})({NAME})(?=[，。；！]|$)"
        return any(matches(*pair) for pair in re.findall(pattern, line))
    return any(
        matches(edge["actor"], edge["recipient"])
        and normalize_item(edge["item"]) == request.item
        and request.verb in ("给", transfer_verb(line, edge))
        for edge in TRANSFER.finditer(line)
    )


def chain(request, term, quotes):
    """Resolve the known prefix and expose only the next missing role."""
    path = []
    seen = {term}
    for role in request.roles:
        # Repeated statements of the same relationship corroborate one person.
        # Keep the first observed source so the next lookup can still cite it.
        options = {}
        for span, line in quotes.items():
            for name in bindings(term, role, line):
                options.setdefault(name, span)
        if not options:
            return path, term, role
        if len(options) > 1:
            return None
        term, span = options.popitem()
        if term in seen or not named(term):
            return None
        seen.add(term)
        path.append(span)
    return path, term, None


def walk(request, term, quotes):
    result = chain(request, term, quotes)
    if not result or result[2]:
        return []
    path, term, _ = result
    if request.verb == "identity":
        # A title can link two explicit occurrences of "王老师" but cannot
        # supply a person's name. A declared pen name is a separate fact.
        if TITLE.search(term) and not re.fullmatch(query.LABEL, request.roles[-1]):
            return []
        return sorted(set(path))
    return unique((*path, span) for span, line in quotes.items() if action(request, term, line))


def bridges(q, root, term, line):
    """Candidate lookup keys only. The authority for the next step is its source ID."""
    if term and (match := query.ROLE_HEAD.match(q)):
        yield from bindings(term, match[2], line)
    yield from derived(q, root, line)
    if not term or not certain(line) or term not in line:
        return
    if not DENY.search(line):
        if PRONOUN.search(q) and (call := CALL.search(line)) and call[3] == term:
            yield call[1]
        if re.search("亲属|亲戚", q):
            for owner, _, person in role_terms(line):
                if person == term:
                    yield owner
        if re.search("署名|落款", q) and re.search("署名|落款", line):
            yield from UNIT.findall(line)
    if term == root and (query.HANDOVER.match(q) or re.search("先后|经谁|收件人|接手人|接收人", q)):
        for edge in TRANSFER.finditer(line):
            item = normalize_item(edge["item"])
            if item and item in q and term in (edge["actor"], item) and not DENY.search(line):
                yield edge["recipient"]
    if re.search("分给|发给|分到|归哪", q) and (match := GROUP.search(line)):
        yield match[1]
    if re.search("负责|分工|手中|还是", q):
        for role, person in SIBLINGS.findall(line):
            if role in q or person in q or "分工" in q:
                yield person
    if query.TIMESPAN.search(q):
        nick = re.search(
            rf"(?:^|[，。；])({NAME})是[^。；]{{1,24}}(?:叫|称|唤)(?:他|她)?(?:叫|为|作)?{re.escape(term)}",
            line,
        )
        if nick:
            yield nick[1]


def derived(q, root, line):
    """Short references can acquire a full name only through an explicit record."""
    if not root and certain(line) and not DENY.search(line) and (hint := CONTAINER.match(q)):
        name = re.match(rf"^([\w·]{{2,10}})上{hint[2]}(?:着|有|了)", line)
        if name and name[1].endswith(hint[1].removesuffix("子") or hint[1]):
            yield name[1]
    if re.search("多久|相隔|间隔", q) and label(line) == "SELF_REPORT":
        # The dated record must also be independently verified by the time join.
        m = re.search(r"(?:是|在|记得)([\w·]{2,8}?)(?:那[天日夜晚]|的时候)", line)
        if m:
            yield m[1]
    if not root or root not in line or not certain(line) or DENY.search(line):
        return
    if re.search("写|印|画|刻|背面|里面", q):
        took = re.match(
            re.escape(root)
            + r"(拿出|抽出|取出|找到|发现|摸到|捡到)的([\w·]{1,8}?)(?:上|里|内|中|[，,])",
            q,
        )
        if took:
            action, item = took.groups()
            match = re.search(
                re.escape(root)
                + rf"[^。；]{{0,36}}{action}了?(?:一[张个件只封本枚把])?([\w·]{{2,8}})(?=[，。；！]|$)",
                line,
            )
            if match and match[1].endswith(item.removesuffix("子") or item):
                yield match[1]
    # A noun used with a classifier can be shortened in a later clause.
    if re.search("哪一?版|哪一?份", q):
        for item in UNIT.findall(line):
            if item[-1] in q and line.startswith(root):
                yield item


def clock_span(q, quotes):
    """Bind two timestamped actions to the same explicit subject."""
    match = query.TIMESPAN.search(q)
    if not match or not re.search("分钟|小时|多久|钟头", q) or re.match("本人|他|她", match[2]):
        return None

    owner = q[: match.start()]
    if owner and not re.fullmatch(r"[\w·]{2,12}", owner):
        return []
    if not re.fullmatch(
        r"(?:了)?(?:多长时间|多久|多少|几)(?:个)?(?:分钟|小时|钟头)?", q[match.end() :]
    ):
        return []

    def subjects(event):
        # A bare verb can omit the activity only when the subject names it.
        cue = event[:2] if re.match("开始|结束|恢复|暂停", event) else event
        for span, line in quotes.items():
            if not certain(line) or DENY.search(line) or len(TIME.findall(line)) != 1:
                continue
            for phrase in re.split("[，。；]", line):
                if not TIME.search(phrase) or cue not in phrase:
                    continue
                before, tail = phrase.split(cue, 1)
                head = re.split(r"显示|记录|记载|写着|注明|标明|[：:](?!\d)", before)[-1]
                head = TIME.sub("", head)
                head = re.sub(r"(?:在|于)?(?:上午|下午|晚上|早上|凌晨)?$", "", head)
                if cue != event and not tail.startswith(event[len(cue) :]):
                    activity = event[len(cue) :]
                    if not head.endswith(activity) and not (
                        activity == "比赛" and head.endswith(("对局", "赛事", "球赛", "棋局"))
                    ):
                        continue
                    if not re.fullmatch(r"(?:的?时间|时刻)?(?:是|为|在|于)?", TIME.sub("", tail)):
                        continue
                if re.fullmatch(r"[\w·]{2,12}", head) and (not owner or owner == head):
                    yield span, head

    return unique(
        (a, b)
        for a, left in subjects(match[1])
        for b, right in subjects(match[2])
        if a < b and left == right
    )


def transfer_verb(line, edge):
    return line[edge.end("item") : edge.start("recipient")].removesuffix("了")


def matches_exchange(exchange, line):
    actor, item, verb, recipient = exchange.groups()
    if not certain(line) or DENY.search(line):
        return False
    return any(
        (actor == "谁" or actor == edge["actor"])
        and (recipient == "谁" or recipient == edge["recipient"])
        and named(edge["recipient"])
        and named(edge["actor"])
        and normalize_item(item)
        and normalize_item(edge["item"]).endswith(normalize_item(item))
        and transfer_verb(line, edge) == verb
        for edge in TRANSFER.finditer(line)
    )


def delivered(m, quotes):
    actor, verb, person = m.groups()
    return unique(
        (span,)
        for span, line in quotes.items()
        if certain(line) and not DENY.search(line)
        for edge in TRANSFER.finditer(line)
        if edge["actor"] == actor
        and edge["recipient"] == person
        and transfer_verb(line, edge) == verb
        and (item := normalize_item(edge["item"]))
        and not UNRESOLVED_ITEM.fullmatch(item)
    )


@dataclass(frozen=True)
class Inquiry:
    speaker: str
    subject: str
    verb: str


def inquiry(question) -> Inquiry | ownership.Request | None:
    """Use the same patterns for finding missing statements and verifying them."""
    q = question.strip().rstrip("？?")
    if m := claims.DURATION.fullmatch(q):
        return Inquiry(m[1] or m[2], m[3], m[5])
    if (m := claims.COUNT.fullmatch(q)) and m[1]:
        return Inquiry(m[1], m[2], m[4] or m[3])
    if m := reasoning.TRANSFER_REPORT.fullmatch(q):
        return Inquiry(m[1], m[2], m[5])
    return ownership.parse(q)


@dataclass(frozen=True)
class Lookup:
    source: Span
    term: str
    required: tuple[Span, ...]
    kind: str | None = None


def pending_lookup(session, quotes):
    """A directed prompt can locate its reply. A literal item can locate its class."""
    request = session.inquiry
    text = session.tools.prefix.text
    if isinstance(request, ownership.Request):
        possible = set(ownership.candidates(request, quotes, text))
        if len(possible) > 1:
            return None
        if possible:
            account, item, typed = possible.pop()
            if (
                typed
                or item not in quotes[account.span]
                or any(ownership.membership(item, request.kind, line) for line in quotes.values())
            ):
                return None
            return Lookup(account.span, item, tuple(account.proof().required), request.kind)
    if not request.speaker:
        return None
    prompts = [
        s
        for s, line in quotes.items()
        if request.verb in line and speech.asked(line, request.speaker, request.subject)
    ]
    if len(prompts) != 1 or any(touching(text, prompts[0], s) for s in quotes):
        return None
    # Both literals come from the prompt. Repeating the initial selection
    # would be rejected as a duplicate search before the tool could run.
    source = prompts[0]
    term = request.speaker if request.subject == session.tools.term else request.subject
    return Lookup(source, term, (source,))


def next_action(session):
    root = session.tools.term
    if session.inquiry:
        lookup = pending_lookup(session, observed(session))
        if not lookup or ("search", lookup.term, None) in session.seen:
            return None
        source = next(k for k, span in session.spans.items() if span == lookup.source)
        return Action(tool="search", source=source, term=lookup.term)
    if session.request:
        result = chain(session.request, root, observed(session))
        if not result:
            return None
        path, term, role = result
        if (
            not path
            or ("search", term, None) in session.seen
            or (not role and session.request.verb == "identity")
        ):
            return None
        source = next(eid for eid, span in session.spans.items() if span == path[-1])
        return Action(tool="search", source=source, term=term)
    for step in reversed(session.observations):
        if step["tool"] != "search":
            continue
        for eid in step["ids"]:
            for word in bridges(session.question, root, step["term"], session.quote(eid)):
                if 1 < len(word) <= 24 and ("search", word, None) not in session.seen:
                    return Action(tool="search", source=eid, term=word)
    return None


def complete(session):
    """Run local follow-ups within the normal shared step, character and quote caps."""
    while session.remaining and (lookup := next_action(session)):
        session.execute(lookup)


def observed(session):
    return {span: session.quote(eid) for eid, span in session.spans.items()}


def proof(session, *, selected=None):
    """Expose complete groups to the planner and return only verified answers on selection."""
    # Evaluate joint obligations before a single-sentence filter can discard
    # the introduction, the speaker or the reply. Only observed spans may win.
    term = session.tools.term
    decision = reasoning.assess(session.question, observed(session), session.tools.prefix.text)
    if decision is None:
        path = resolve(session) if session.direct_search else None
        citations = path
    else:
        path = decision.required
        citations = list(decision.citations)
    if not path:
        return path
    if (
        len(path) > 3
        or (selected is not None and not set(path).issubset(selected))
        or (
            term
            and not session.direct_search
            and not any(term in session.tools.prefix.text[slice(*s)] for s in citations)
            and not (
                term in session.question
                and any(term in session.tools.prefix.text[slice(*s)] for s in path)
            )
        )
    ):
        return []
    # A quote fetched using an unrelated, unselected source must not stand
    # in for a missing hop, even if its text happens to contain the answer.
    reached = set()
    for step in session.observations:
        if not step["source"] or step["source"] in reached:
            reached.update(i for i in step["ids"] if session.spans[i] in path)
    if len(reached) != len(set(path)):
        return []
    return path if selected is None else citations


def resolve(session):
    """Validate against all observations. The caller still enforces the selected subset."""
    term, q = session.tools.term, session.question
    if comparison(q):
        return None
    quotes = observed(session)
    if session.request:
        return walk(session.request, term, quotes) if term else []
    if not term and query.ROLE_HEAD.match(q):
        return []
    if item := query.ASK_ITEM.fullmatch(q):
        return delivered(item, quotes)
    pair = clock_span(q, quotes)
    if pair is not None:
        return pair
    text = session.tools.prefix.text
    path = bundle(term, q, quotes, text) if term else None
    if path:
        if (event := query.RELATIVE_EVENT.search(q)) and not any(
            "".join(event.groups()) in quotes[s] for s in path
        ):
            return []
        return path if any(term in quotes[s] for s in path) else []
    # A derived noun cannot stand in for an omitted introductory quote.
    names = {(s, noun) for s, line in quotes.items() for noun in derived(q, term, line)}
    if not names:
        return [] if query.ROLE_ACTION.match(q) else path
    if len(names) > 1:
        return []
    source, noun = names.pop()
    linked = bundle(noun, q, quotes, text)
    return linked if linked and source in linked else []


def indexed(session, target, source=""):
    """Use exact postings for a known relation. None delegates to ranked retrieval."""
    if source and session.inquiry:
        lookup = pending_lookup(session, observed(session))
        if lookup and lookup.source == session.spans[source] and lookup.term == target.term:
            if lookup.kind is None:
                return target.adjacent_reply(lookup.source)
            return target.find_facts(
                [(lookup.term, lookup.kind)],
                lambda line: ownership.membership(lookup.term, lookup.kind, line) != 0,
            )
    request = session.request
    if not request or not session.tools.term:
        return None
    step = chain(request, session.tools.term, observed(session))
    if not step or step[1] != target.term:
        return None
    _, term, role = step
    if role:
        alternatives = [(term, role)]
        if role in ("老师", "师父", "师傅"):
            alternatives.extend([("教" + term,), ("教过" + term,)])
        # The two-hit conflict check must see distinct identities. Otherwise
        # two recent mentions can hide an older, contradictory assignment.
        seen = set()

        def new_binding(line):
            names = set(bindings(term, role, line))
            if names <= seen:
                return False
            seen.update(names)
            return True

        return target.find_facts(alternatives, new_binding)
    if request.verb == "identity":
        return None
    verb = request.verb[0] if request.verb in {"帮助", "救了"} else request.verb
    required = tuple(word for word in (term, request.item, verb) if word)
    return target.find_facts([required], lambda line: action(request, term, line))


def reserve(session, target, spans, count, budget):
    root, q = session.tools.term, session.question
    text = target.prefix.text
    if not root and len(spans) < count and not session.observations:
        # Independent clues may reside in different chapters. No fragment
        # score authorizes an answer or supplies an implicit subject. A good
        # hit for one clause should not suppress the other half of the question.
        known = [text[slice(*span)] for span in spans]
        words = [w for w in query.fragments(q) if not any(w in line for line in known)]
        left = budget - sum(map(len, known))
        spans = [*spans, *target.prefix.by_clues(words, count - len(spans), left)]
    if session.inquiry:
        if not session.observations and session.remaining > 1:
            pool = {span: text[slice(*span)] for span in spans}
            pending = pending_lookup(session, pool)
            if pending:
                required = list(pending.required)
                spans = required + [span for span in spans if span not in required]
                # Keep space for a missing reply, then up to two records
                # about the type (a definition and a possible contradiction).
                slots = int(pending.kind is None)
                if isinstance(session.inquiry, ownership.Request):
                    slots += 2
                reserved = min(slots, max(count - len(required), 0))
                count -= reserved
                cost = sum(len(pool[s]) for s in required)
                budget = min(budget, max(cost, budget - 480 * reserved))
        return spans, count, budget
    if session.request:
        return spans, count, budget
    # Keep two slots for a third lookup when the first bridge yields another.
    starts = [span for span in spans if any(bridges(q, root, target.term, text[slice(*span)]))]
    if starts and session.remaining > 1:
        spans = starts + [span for span in spans if span not in starts]
        if not session.observations:
            count, budget = min(count, 4), min(budget, 1100)
        elif len(session.observations) == 1 and count >= 3:
            count, budget = count - 2, max(1, budget - 480)
    return spans, count, budget
