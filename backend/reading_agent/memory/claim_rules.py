"""Resolve complete handoff statements and explicit identity retractions."""

import re

from ..language import VERBS, normalize_item

NAME = r"[\u4e00-\u9fff·]{2,6}?"
ITEM = r"[\w·]{1,12}?"
ALIAS_WORD = r"(?:化名|笔名|别名|真名|本名)"
DENIAL = re.compile(
    rf"({NAME})(?:明确|公开|郑重|亲口)?否认(?:了)?(?:自己(?:的)?{ALIAS_WORD}是|自己是)?"
    rf"({NAME})(?:是(?:自己|[他她])的{ALIAS_WORD})?"
)
NOT_SAME = re.compile(
    rf"({NAME})(?:澄清(?:自己)?)?(?:的{ALIAS_WORD})?(?:并非|并不是|不是)"
    rf"({NAME})(?:的{ALIAS_WORD})?"
)
GIVE = rf"(?:{VERBS['GIVE']})"
ACTIVE = re.compile(
    rf"({NAME})(?:随后|接着|后来|然后|之后)?[又再]?[把将]({ITEM})({GIVE})了?({NAME})"
)
PASSIVE = re.compile(rf"({ITEM})是?(?:被|由)({NAME})({GIVE})了?({NAME})")
NOUN = re.compile(rf"(?:[把将]({ITEM})(?={GIVE})|({ITEM})(?=是?(?:被|由).{{0,8}}{GIVE}))")
SEQUENCE = re.compile(r"^(?:随后|接着|后来|然后|之后)[，,]?")
BACKWARD = re.compile(r"先前|曾经|早先|此前|原来|前日|昨天|回忆|当年|之前|上周|昨日")
TIME = re.compile(
    r"^(?P<day>当天|当日|当晚|次日|翌日|第二天|今天|今日)?"
    r"(?P<period>凌晨|清晨|早上|上午|中午|下午|傍晚|晚上)?"
    r"(?:(?P<hour>[零〇一二两三四五六七八九十\d]{1,3})"
    r"(?:[点时](?P<minutes>半|[零〇一二三四五六七八九十\d]{1,3}分)?|[:：](?P<digits>\d\d)))?[，,]?"
)
INDEFINITE = re.compile("某人|别人|他人|某位|某个|陌生人|对方|谁|不详|未知|未明")
UNCERTAIN_TRANSFER = "unresolved_transfer"
RETRACTION = "denied_identity"


def denial(clause):
    if (
        "否认" in clause
        and ("自己是" in clause or re.search(ALIAS_WORD, clause))
        and (match := DENIAL.fullmatch(clause))
    ):
        return match[1], RETRACTION, match[2], ""
    if match := NOT_SAME.fullmatch(clause):
        return match[1], RETRACTION, match[2], ""
    return None


def transfer(clause):
    """A later but unresolved occurrence cannot certify an earlier 'last' event."""
    if not re.search(GIVE, clause):
        return None
    head = TIME.sub("", clause, count=1)
    first, *rest = re.split("[，,；;]", head)
    active = ACTIVE.fullmatch(first)
    passive = PASSIVE.fullmatch(first)
    if active or passive:
        if active:
            actor, item, verb, recipient = active.groups()
        else:
            item, actor, verb, recipient = passive.groups()
            if "是被" in first or "是由" in first:
                recipient = recipient.removesuffix("的")
        item = normalize_item(item)
        if not item or item in {"它", "东西", "物品"}:
            return None
        if not (
            BACKWARD.search(clause)
            or len(recipient) < 2
            or actor == recipient
            or recipient == "自己"
            or INDEFINITE.search(actor)
            or INDEFINITE.search(recipient)
            or any(re.search(GIVE, part) for part in rest)
        ):
            return actor, verb, recipient, item
    # Only mark the named item; do not turn uncertainty into an actor edge.
    for part in [first, *rest]:
        if m := NOUN.search(part):
            item = normalize_item(m[1] or m[2])
            if item:
                return item, UNCERTAIN_TRANSFER, "", item
    return None


def _number(value):
    if value.isdecimal():
        return int(value)
    value = value.replace("两", "二").replace("〇", "零")
    digits = "零一二三四五六七八九"
    if not all(char in digits + "十" for char in value):
        return None
    if "十" in value:
        left, _, right = value.partition("十")
        if len(left) > 1 or len(right) > 1 or "十" in right:
            return None
        return 10 * digits.index(left or "一") + digits.index(right or "零")
    return digits.index(value) if len(value) == 1 else None


def _minutes(match):
    hour = _number(match["hour"])
    m = match["minutes"] or match["digits"] or "0"
    minutes = 30 if m == "半" else _number(m.removesuffix("分"))
    if hour is None or minutes is None or hour >= 24 or minutes >= 60:
        return None
    if match["period"] in {"中午", "下午", "傍晚", "晚上"} and hour < 12:
        hour += 12
    return hour * 60 + minutes


def time_conflict(previous, following):
    """A later sentence alone cannot reverse explicit same-day timestamps."""
    left, right = (TIME.match(SEQUENCE.sub("", line)) for line in (previous, following))
    if right["day"] in {"次日", "翌日", "第二天"} or not (left["hour"] and right["hour"]):
        return False
    a, b = _minutes(left), _minutes(right)
    return a is None or b is None or a >= b
