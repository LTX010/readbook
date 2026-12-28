"""V2 literal search over the authorized prefix, independent of who chose the action."""

import re

from ..contracts import ToolAction
from ..evidence.checks import direct, grounding, handoff, numbered, records, roles
from ..evidence.checks.comparison import TIME
from ..evidence.checks.joins import TRANSFER, normalize_item
from ..evidence.checks.references import NAME, PRONOUN, ROLE, SIBLINGS, certain, role_terms
from ..evidence.checks.role_chain import review_occupations
from ..language import DENY, VERBS, label


def observed(session):
    return {span: session.quote(eid) for eid, span in session.spans.items()}


def _matches(prefix, alternatives, eligible, limit=2):
    """Search exact postings before a frequent bystander can displace an endpoint."""
    found = []
    for required in alternatives:
        for span in prefix.matching_passages(required, required):
            if span not in found and eligible(prefix.text[slice(*span)]):
                found.append(span)
                if len(found) == limit:
                    return found
    return found


def _role_lookup(target, request, term, role, window):
    if not role:
        verb = request.verb[0] if request.verb in {"帮助", "救了"} else request.verb
        required = tuple(word for word in (term, request.item, verb) if word)
        return _matches(target.prefix, [required], lambda line: roles.action(request, term, line))
    alternatives = [(term, role)]
    if role in ("老师", "师父", "师傅"):
        alternatives.extend([("教" + term,), ("教过" + term,)])
    # Repetitions corroborate a single identity, a distinct identity is a conflict.
    seen = set()

    def new_binding(line):
        names = set(roles.bindings(term, role, line))
        if names <= seen:
            return False
        seen.update(names)
        return True

    spans = _matches(target.prefix, alternatives, new_binding)
    if len(seen) == 1 and role == request.roles[-1] and request.verb != "identity":
        # A nearby explicit action may already be visible to a single search.
        # Never issue a second distant lookup without a sourced planner action.
        actor = next(iter(seen))
        for span in target.prefix.nearby(spans[0][0]):
            if span not in spans and roles.action(request, actor, target.prefix.text[slice(*span)]):
                spans.append(span)
                if len(spans) >= window.slots:
                    break
    return spans


def search_candidates(session, target, window):
    """None delegates to the normal registry. The caller owns authorization and charging."""
    q = session.cleaned_question
    term = target.term
    if not term and session.handoff and session.handoff.joined:
        # A name and an object can run together in the question but appear
        # in either order in the book. Recover their boundary from a transfer.
        joined = session.handoff.joined
        target.calls.append("search")
        return _matches(
            target.prefix,
            [(joined[:2], joined[-1])],
            lambda line: any(
                actor + item == joined for _, actor, item, _, _ in handoff.transfers(line)
            ),
            window.slots,
        )
    if term and numbered.reference(q):
        target.calls.append("search")
        return _matches(
            target.prefix,
            [(term,)],
            lambda line: bool(numbered.identifiers(q, {0: line})),
            window.slots,
        )
    owner, request = session.role
    if request:
        step = roles.chain(request, owner, observed(session))
        if step and step[1] == term and (step[2] or request.verb != "identity"):
            target.calls.append("search")
            return _role_lookup(target, request, term, step[2], window)
    if term and q.startswith(term + "的") and re.search("收件人|接收人|接手人", q):
        target.calls.append("search")
        return _matches(
            target.prefix,
            [(term,)],
            lambda line: (
                certain(line)
                and not DENY.search(line)
                and any(normalize_item(edge["item"]) == term for edge in TRANSFER.finditer(line))
            ),
            window.slots,
        )
    if exchange := direct.EXCHANGE.fullmatch(q):
        actor, item, verb, recipient = exchange.groups()
        if "谁" in (actor, recipient) and term in {actor, item, recipient, ""}:
            required = tuple(
                word
                for word in (actor, normalize_item(item), verb, recipient)
                if word and word != "谁"
            )
            target.calls.append("search")
            return _matches(
                target.prefix, [required], lambda line: direct.matches_exchange(exchange, line)
            )
    if item := direct.ASK_ITEM.fullmatch(q):
        target.calls.append("search")
        return _matches(
            target.prefix, [item.groups()], lambda line: certain(line) and not DENY.search(line)
        )
    if (
        (span := direct.TIMESPAN.search(q))
        and not records.INTERRUPT.fullmatch(q)
        and not re.match("本人|他|她", span[2])
        and re.search("多久|几分钟|几小时", q)
    ):
        target.calls.append("search")
        timed = []
        for event in span.groups():
            timed.extend(
                _matches(
                    target.prefix, [(event[:2],)], lambda line: certain(line) and TIME.search(line)
                )
            )
        return list(dict.fromkeys(timed))
    if not term and linked_search(q) and grounding.bundle("", q, {}, "") is not None:
        # Independent clauses may occur in different paragraphs. Preserve the
        # ordinary hits and use leftover capacity for uncovered literal clues.
        spans = target.search(session.question, window.slots, window.chars)
        remaining = window.chars - sum(b - a for a, b in spans)
        for word in fragments(q):
            if len(spans) >= window.slots or remaining <= 0:
                break
            if any(word in target.prefix.text[a:b] for a, b in spans):
                continue
            for a, b in target.prefix.matching_passages((word,), (word,)):
                if b - a <= remaining:
                    spans.append((a, b))
                    remaining -= b - a
                    break
        return spans
    return None


CALL = re.compile(rf"({NAME})(?:喊|叫|唤)了?一?声?({ROLE})[，。]([他她])")
UNIT = re.compile(r"一[张幅本份件个枚封把台]([\w·]{2,10})(?=[，。；！]|$)")
GROUP = re.compile(r"(?:分给|发给|归)了?两(?:位|名|个)([\w·]{2,8})(?=[。，；！]|$)")


def fragments(question):
    """Return independent literal clues, dropping interrogatives and function words."""
    parts = re.split(
        r"\W+|我想知道|请问|究竟|到底|哪[一两几位个种件里儿]*|多久|多少|什么|怎么|如何|为什么|"
        r"是否|分别|还有|相隔|间隔|还是|实际|当时|请把|直接|之前|以后|最后|第一次|首次|"
        r"[的了吗是在把将和与从到谁几]",
        question,
    )
    span = direct.TIMESPAN.search(question)
    if span:
        parts = [*span.groups(), *parts]
    words = []
    for part in parts:
        if len(part) < 2:
            continue
        words.extend(part[i : i + 2] for i in range(len(part) - 1))
    words = list(dict.fromkeys(words))
    if len(words) > 12:
        return [words[i * (len(words) - 1) // 11] for i in range(12)]
    return words


def bridges(q, root, term, line):
    """Candidate lookup keys only. The authority for the next step is its source ID."""
    if term and (match := direct.ROLE_HEAD.match(q)):
        yield from roles.bindings(term, match[2], line)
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
    if term == root and (
        direct.HANDOVER.match(q) or re.search("先后|经谁|收件人|接手人|接收人", q)
    ):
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
    if direct.TIMESPAN.search(q):
        nick = re.search(
            rf"(?:^|[，。；])({NAME})是[^。；]{{1,24}}(?:叫|称|唤)(?:他|她)?(?:叫|为|作)?{re.escape(term)}",
            line,
        )
        if nick:
            yield nick[1]


def derived(q, root, line):
    """Short references can acquire a full name only through an explicit record."""
    if not root and certain(line) and not DENY.search(line) and (hint := direct.CONTAINER.match(q)):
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


def _occupation_links(session):
    for eid in session.spans:
        line = session.quote(eid)
        if not certain(line) or DENY.search(line):
            continue
        for edge in TRANSFER.finditer(line):
            if edge["actor"] == session.tools.term:
                yield eid, edge["recipient"]
        for match in re.finditer(
            rf"^({NAME})(?:曾经|曾)?(?:{VERBS['HELP']})了?({NAME})[。！]?$", line
        ):
            if any(
                step["term"] == match[1] and eid in step["ids"] for step in session.observations
            ):
                yield eid, match[2]


def followup_action(session):
    if numbered.reference(session.question):
        quotes = {eid: session.quote(eid) for eid in session.spans}
        for eid, terms in numbered.identifiers(session.question, quotes).items():
            for word in terms:
                if ("search", word, None) not in session.seen:
                    return ToolAction(tool="search", source=eid, term=word)
    q = session.cleaned_question
    root = session.tools.term
    if review_occupations(session.question, {}) is not None:
        for eid, term in _occupation_links(session):
            if ("search", term, None) not in session.seen:
                return ToolAction(tool="search", source=eid, term=term)
    for step in reversed(session.observations):
        if step["tool"] != "search":
            continue
        for eid in step["ids"]:
            for word in bridges(q, root, step["term"], session.quote(eid)):
                if 1 < len(word) <= 24 and ("search", word, None) not in session.seen:
                    return ToolAction(tool="search", source=eid, term=word)
    return None


def linked_search(q):
    return bool(
        numbered.reference(q)
        or direct.ROLE_HEAD.match(q)
        or direct.HANDOVER.match(q)
        or direct.TIMESPAN.search(q)
        or direct.CONTAINER.match(q)
        or PRONOUN.search(q)
        or direct.PRONOUN_CHOICE.search(q)
        or re.search(
            "亲属|亲戚|署名|落款|收件人|接收人|接手人|分给|发给|负责|分工|手中|背面|哪一?版", q
        )
        or review_occupations(q, {}) is not None
    )
