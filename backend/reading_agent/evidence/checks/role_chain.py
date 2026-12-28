"""Require independent support for each link before attributing a role."""

import re

from ...language import UNCERTAIN, VERBS, normalize_item
from .discourse import reliable
from .handoff import WHEN
from .roles import named

_POSITION = re.compile(r"担任|职位|职务|任职|身份|从事|职业|岗位")
_RECIPIENT = re.compile(
    r"^(?:请问[，,]?|此前|当时)?(?P<giver>[\w·]{2,8}?)(?:把|将)?"
    r"(?:(?P<verb>赠送?|送|递|转交|交付?|寄|借)(?P<short>[\w·]{1,10}?)的(?:对象|人)|"
    rf"(?P<item>[\w·]{{1,12}}?)(?P<give>{VERBS['GIVE']})了?(?:谁|哪位))"
)
_HELP = re.compile(rf"(?:{VERBS['HELP']})")
_GIFT = r"(?:赠送给|赠给|送给)"
_DENIAL = re.compile(
    r"否认了?(?:自己)?|并非|并不|不是|从未|并未|(?:从来|根本|并)?没有|未曾|不曾|没|未|不"
)
_FOLLOWUP = re.compile(
    r"[过了]?(?:谁|哪位)[，,？?；;](?:受助[者人]|被帮助的人|获救者|被救者|此人|对方|[他她])"
    r"(?:在(?P<org>[\w·]{2,16}?)(?:中|里|内)?)?"
    r"(?:担任(?:了)?(?:什么|何种|哪种)(?:职务|职位|角色|工作)?|"
    r"的?(?:职位|职务|身份|职业|岗位)是什么|从事什么工作)[呢吗]?[？?]?"
)
# A bare affiliation can describe a visitor or a relative. Require an office
# noun there. Explicit 担任/任 constructions can introduce unfamiliar titles.
_OFFICE = re.compile(
    r"(?:员|师|长|官|手|工|士|事|助理|主任|主席|秘书|主管|经理|总监|编辑|编剧|"
    r"导演|制片人|主持人|发言人|负责人|顾问|场务|会计|出纳|裁判|评委|代表|医生)$"
)


def _ambiguous(name, lines):
    who = re.escape(name)
    pattern = re.compile(
        rf"(?:同名的?|另(?:一[个位名]|有一[个位名])|两[个位名])(?:也?叫|名叫)?{who}|"
        rf"{who}(?:也?有同名|是同名|同名|有两[个位名])|与{who}同名|"
        rf"两[个位名][\w·]{{0,6}}都叫{who}"
    )
    return any(pattern.search(line) for line in lines)


def _single(pattern, quotes):
    """Compare denials of the same binding, not unrelated negative statements."""
    positive = []
    denied = set()
    for span, line in quotes.items():
        if reliable(line) and not UNCERTAIN.search(line) and (match := pattern.fullmatch(line)):
            positive.append((span, match[1]))
        for clause in re.split("[，,；;。]", line):
            if not _DENIAL.search(clause):
                continue
            # Preserve the copula in 不是, and restore it in 并非.
            fact = _DENIAL.sub(lambda m: "是" if m[0] in {"不是", "并非"} else "", clause)
            if match := pattern.fullmatch(fact):
                denied.add(match[1])
    if len(positive) == 1 and positive[0][1] not in denied:
        return positive[0]
    return None


def _origin(start):
    verb = start["give"] or start["verb"] + "给"
    if verb in {"赠给", "赠送给", "送给"}:
        verb = _GIFT
    elif verb == "交付给":
        verb = "(?:交付给|交给)"
    item = normalize_item(start["item"] or start["short"])
    if not item:
        return None
    obj = re.escape(item) + ("子?" if start["short"] and len(item) == 1 else "")
    giver = re.escape(start["giver"])
    return re.compile(rf"(?:{giver}[把将]{obj}|{obj}(?:被|由){giver}){verb}[过了]?([\w·]{{2,8}})")


def review_occupations(question, quotes):
    """Resolve a recipient, the person they helped and that person's position."""
    start = _RECIPIENT.search(question)
    if (
        not start
        or not (helped := _HELP.search(question, start.end()))
        or not _POSITION.search(question)
    ):
        return None
    followup = _FOLLOWUP.fullmatch(question[helped.end() :])
    bridge = question[start.end() : helped.start()]
    if not followup or not re.fullmatch(
        r"[，,？?]?(?:受赠[者人]|收件人|接收[者人]|此人|对方|[他她])?(?:曾经|曾|又|后来)?", bridge
    ):
        return []
    lines = {
        span: WHEN.sub("", text.strip().rstrip("。！!")).lstrip("，,")
        for span, text in quotes.items()
    }
    origin = _origin(start)
    if not origin or not (delivery := _single(origin, lines)):
        return []
    first, actor = delivery
    action = re.compile(rf"{re.escape(actor)}(?:曾经|曾)?{helped[0]}[过了]?([\w·]{{2,8}})")
    if not (event := _single(action, lines)):
        return []
    second, person = event
    for who in (start["giver"], actor, person):
        if not named(who) or _ambiguous(who, lines.values()):
            return []
    if actor in {start["giver"], person}:
        return []

    # Bind the organization to the office itself, not a bystander or a relative.
    org = re.escape(followup["org"]) if followup["org"] else r"[\w·]{2,16}"
    predicates = rf"是{org}的|在{org}(?:中|里|内)?(?:担任|任|从事|是)|担任{org}的"
    if not followup["org"]:
        predicates += "|是|担任|从事"
    name = re.escape(person)
    role = re.compile(rf"{name}(?:{predicates})[过了]?([^\W的]{{2,12}})")
    if not (position := _single(role, lines)):
        return []
    third, title = position
    if not named(title) or (
        "是" in lines[third][len(person) : -len(title)] and not _OFFICE.search(title)
    ):
        return []
    denial = re.compile(
        rf"{name}(?:并非|不是|从未担任过?){title}(?=[，。；]|$)|"
        rf"{name}是{org}的{title}(?:的)?(?:说法|消息)?(?:被否认|有误|不实|是假的)|"
        rf"{name}(?:从未|没有|并未)在{org}任职|{org}的{title}(?:不是|并非){name}|"
        rf"{name}在{org}(?:从未|没有|并未)任职"
    )
    if len({first, second, third}) != 3 or any(denial.search(line) for line in lines.values()):
        return []
    return [first, second, third]
