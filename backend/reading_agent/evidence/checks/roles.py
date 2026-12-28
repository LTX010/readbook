"""Follow literal, visible links without crossing the reading cursor."""

import re
from dataclasses import dataclass

from ...contracts import ReviewResult
from ...language import DENY, VERBS, label
from .discourse import NAME_FIELD
from .joins import ALIAS, TRANSFER, normalize_item, owns_alias
from .references import NAME, ROLE, TITLES, ambiguous_name, certain, role_terms, unique

GIVE = VERBS["GIVE"]
ITEM = r"[\w·]{1,12}?"
ROLE_WORD = r"[^\W的把将谁是]{2,6}"
HELP_VERBS = rf"{VERBS['HELP']}|帮[了过]|救过|救"
# An unfamiliar role ("领航员", "场务") is usable only if a full definition
# and a matching predicate can be checked later. Do not maintain a cast list.
LINK_END = rf"(?:[用以](?:自己的|其)?(?:化名|笔名|别名)|(?:曾经|曾|以前)?(?:[把将]|{HELP_VERBS})|是谁$|叫什么(?:名字)?$)"
LINK_ROLE = rf"[^\W的把将谁是]{{2,6}}?(?=(?:的[^\W的把将谁是]{{2,6}})?{LINK_END})"
ROLE_HEAD = re.compile(rf"^({NAME})(?:过去|以前|曾经)?的({LINK_ROLE}|{ROLE})")
ASK_ROLE = re.compile(rf"(?:谁|哪位)是({NAME})的({ROLE_WORD})")
LABEL = r"别名|网名|笔名|化名|绰号|外号|昵称"
INCOMING = re.compile(
    rf"谁(?:曾经|曾|以前)?(?:[把将](?P<item>{ITEM})(?P<give>{GIVE})|(?P<help>{HELP_VERBS})过?)了?"
    rf"(?P<owner>{NAME})(?P<roles>(?:的{ROLE_WORD}){{1,2}})"
)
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
ALIAS_ROLE = re.compile(rf"^(?:用|以)(?:自己的|其)?({LABEL})")
ROLE_STEP = re.compile(rf"^(?:过去|以前|曾经)?的({LINK_ROLE}|{ROLE}|{LABEL})")
DELIVERY = re.compile(rf"(?:曾经|曾|以前)?[把将]({ITEM})({GIVE}|给)了?(?:谁|哪位)")
HELP = re.compile(rf"(?:曾经|曾|以前)?({HELP_VERBS})过?了?(?:谁|哪位)")
TEACH = re.compile(rf"(?:^|[，。；])({NAME})(?:曾经|曾|以前)?教过?([\w·]{{2,12}})")
LESSON = re.compile(
    r"^(?:如何|怎样|学习|练习|[演绘读写画唱跳弹踢下学练做游骑打说]\w$|\w[学文语理史术法]$)"
)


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
    if m := INCOMING.fullmatch(q):
        roles = tuple(m["roles"][1:].split("的"))
        item = m["item"] or ""
        return Request(
            roles, m["give"] or predicate(m["help"]), normalize_item(item) or item, incoming=True
        )
    if m := ASK_ROLE.fullmatch(q):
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
        tail == "是什么" and re.fullmatch(LABEL, steps[-1])
    ):
        return Request(tuple(steps), "identity")
    if m := DELIVERY.fullmatch(tail):
        return Request(tuple(steps), m[2], normalize_item(m[1]) or m[1])
    if m := HELP.fullmatch(tail):
        return Request(tuple(steps), predicate(m[1]))
    return None


def bindings(who, role, line):
    """Extract explicit definitions. A mention, guess or reversed edge is insufficient."""
    if re.fullmatch(LABEL, role):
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


def _participants(request, endpoint, line):
    if request.verb == "identity" or not certain(line) or DENY.search(line):
        return
    if not request.item:
        verb = {"帮助": "帮助[过了]?|帮[了过]", "救了": "救[了过]"}.get(
            request.verb, request.verb + "过?了?"
        )
        pattern = rf"(?:^|[，。；])({NAME})(?:曾经|曾|以前)?(?:{verb})({NAME})(?=[，。；！]|$)"
        pairs = re.findall(pattern, line)
    else:
        pairs = (
            (edge["actor"], edge["recipient"])
            for edge in TRANSFER.finditer(line)
            if normalize_item(edge["item"]) == request.item
            and request.verb in ("给", transfer_verb(line, edge))
        )
    for left, right in pairs:
        actor, person = (right, left) if request.incoming else (left, right)
        if actor == endpoint and named(person) and person != actor:
            yield person


def action(request, endpoint, line):
    return any(_participants(request, endpoint, line))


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
    owner = term
    result = chain(request, term, quotes)
    if result is None:
        return ReviewResult("conflict")
    if result[2]:
        return []
    path, term, _ = result
    if any(ambiguous_name(name, line) for name in (owner, term) for line in quotes.values()):
        return ReviewResult("conflict")
    if request.verb == "identity":
        # A title can link two explicit occurrences of "王老师" but cannot
        # supply a person's name. A declared pen name is a separate fact.
        if TITLE.search(term) and not re.fullmatch(LABEL, request.roles[-1]):
            return []
        return sorted(set(path))
    # A single paragraph may contain competing recipients at identical offsets.
    answers = [
        (span, person)
        for span, line in quotes.items()
        for person in _participants(request, term, line)
    ]
    if len({person for _, person in answers}) > 1:
        return ReviewResult("conflict")
    return unique((*path, span) for span, _ in answers)


def transfer_verb(line, edge):
    return line[edge.end("item") : edge.start("recipient")].removesuffix("了")
