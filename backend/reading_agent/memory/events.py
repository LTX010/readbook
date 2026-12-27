"""Recall literal events from one book without linking identities across read scopes."""

import itertools
import re
from dataclasses import dataclass
from typing import NamedTuple

from ...text import HEADING, sentences
from ..language import DENY, TRANSFER, UNCERTAIN, VERBS, label, normalize_item

NAME = r"[\u4e00-\u9fff·]{2,6}?"
ALIAS = re.compile(rf"({NAME})(?:的|使用的)?(?:化名|别名|笔名)(?:是|为|叫做|叫)({NAME})")
REAL = re.compile(rf"({NAME})的(?:真名|本名)(?:是|为|叫做|叫)({NAME})")
HELP = re.compile(rf"({NAME})({VERBS['HELP']})了?({NAME})")
WITH = re.compile(rf"({NAME})(?:与|跟|和)({NAME})(?:一起|一同)?同行")
AMBIGUOUS = re.compile("同名|重名|另一个|另一位|两位|两个|也叫|并非.{0,8}的化名|化名(?:并非|不是)")
UNCLEAR = re.compile("原计划|想要|决定|准备|如果|据说|传说|声称|据悉|好像|仿佛|猜想|曾打算|自称")
UNNAMED = {"他", "她", "它", "对方", "某人", "别人", "他人", "自己", "有人", "谁", "哪位"}


class Event(NamedTuple):
    start: int
    end: int
    max_input_end: int
    subject: str
    verb: str
    object: str
    item: str = ""


def _claim(line):
    # Only literal, affirmative clauses establish events. Mark ambiguous names separately
    # so they can veto a join even when the conflicting passage isn't a selected quote.
    if AMBIGUOUS.search(line):
        return "", "ambiguous", "", ""
    if (
        label(line) != "QUOTE"
        or DENY.search(line)
        or UNCERTAIN.search(line)
        or UNCLEAR.search(line)
    ):
        return None
    clause = re.sub(r"^(?:随后|接着|后来|然后|之后)[，,]?", "", line.rstrip("。！!"))
    if m := ALIAS.fullmatch(clause):
        return m[1], "alias", m[2], ""
    if m := REAL.fullmatch(clause):
        return m[2], "alias", m[1], ""
    if m := TRANSFER.fullmatch(clause):
        item = normalize_item(m["item"])
        if not item or item in {"它", "东西", "物品"}:
            return None
        verb = clause[m.end("item") : m.start("recipient")].removesuffix("了")
        actor = re.sub(r"(?:随后|接着|后来|然后|之后)?[又再]?$", "", m["actor"])
        if len(actor) < 2:
            return None
        return actor, verb, m["recipient"], item
    if m := HELP.fullmatch(clause):
        return m[1], m[2], m[3], ""
    if m := WITH.fullmatch(clause):
        return m[1], "同行", m[2], ""
    return None


def extract_events(text, start, end):
    """Index only complete statements. The entire input block is a visibility dependency."""
    for a, b in sentences(text, start, end):
        passage = text[a:b]
        # The second sentence in a quoted rumour still belongs to its speaker.
        if HEADING.fullmatch(passage) or re.search('[“”「」『』"]', passage):
            continue
        # A hard chunk boundary can split a sentence. Never turn its tail into a new claim.
        if a == start and a and text[a - 1] not in "\n。？！!?":
            continue
        for part in re.finditer(r"[^。！？!?]+[。！？!?]+", passage):
            line = part[0].lstrip()
            claim = _claim(line)
            if not claim:
                continue
            actor, verb, target, item = claim
            if verb != "ambiguous" and (actor == target or actor in UNNAMED or target in UNNAMED):
                continue
            right = a + part.end()
            yield Event(right - len(line), right, end, actor, verb, target, item)


ITEM_QUESTION = re.compile(
    r"(?P<item>[\w·]{0,14}?)(?P<when>最近一次|最近|最后一次|最后|上一次|先后|依次)"
    rf"(?:被)?(?P<verb>{VERBS['GIVE']}|给|到)了?(?:谁|哪些人|哪几个人)(?:手里|手中)?"
)
HELP_QUESTION = re.compile(rf"([\w·]{{0,8}}?)({VERBS['HELP']})(?:了|过)?(?:谁|哪位)")
WITH_QUESTION = re.compile(r"([\w·]{0,8}?)(?:跟|和|与)谁(?:一起|一同)?同行")
GIVE_QUESTION = re.compile(rf"([\w·]{{0,8}}?)[把将]([\w·]{{1,12}}?)({VERBS['GIVE']})了?谁")


def _conflicts(term, line):
    # A count of two apprentices elsewhere in the sentence says nothing about a name.
    if term not in line:
        return False
    name = re.escape(term)
    return re.search(
        rf"(?:同名的?|重名的?|另一个|另一位|两位|两个|也叫)(?:名叫|叫做|叫)?{name}"
        rf"|{name}(?:也?有|是|与.{{1,6}})?(?:同名|重名)"
        r"|并非.{0,8}的化名|化名(?:并非|不是)",
        line,
    )


class InvalidEvent(ValueError):
    """An indexed fact failed independent source verification."""


def _lookup(reader, prefix, term):
    records = set()
    for event in reader(prefix, term):
        if not 0 <= event.start < event.end <= event.max_input_end <= prefix.scope.cursor:
            raise InvalidEvent("invalid range")
        line = prefix.text[event.start : event.end]
        if event.verb == "ambiguous":
            if _conflicts(term, line):
                return None
            continue
        # Recheck the source, including its roles and tone, before offering it to the agent.
        if _claim(line) != event[3:] or term not in (event.subject, event.object, event.item):
            raise InvalidEvent("unverified indexed event")
        records.add(event)
    return sorted(records)


def actor_events(reader, prefix, term):
    records = _lookup(reader, prefix, term)
    if records is None:
        return None
    return [e for e in records if term in (e.subject, e.object) and e.verb != "alias"]


def _transfers(reader, prefix, item, verb, all_steps):
    records = _lookup(reader, prefix, item)
    path = [e for e in records or () if e.item == item]
    if any(
        re.search(
            r"先前|曾经|早先|此前|原来|前日|昨天|回忆|当年",
            prefix.text[max(e.start - 6, 0) : e.end],
        )
        for e in path
    ):
        return []
    if not path or any(a.object != b.subject for a, b in itertools.pairwise(path)):
        return []
    if all_steps and not 2 <= len(path) <= 3:
        return []
    selected = path if all_steps else path[-1:]
    if verb not in {"到", "给", "交给"} and any(e.verb != verb for e in selected):
        return []
    # Connecting two identical spellings across chapters requires a unique recipient.
    if any(_lookup(reader, prefix, e.object) is None for e in path[:-1]):
        return []
    return selected


def _person(reader, prefix, name, verb, item):
    records = _lookup(reader, prefix, name)
    if records is None:
        return []
    definitions = [e for e in records if e.verb == "alias"]
    if not definitions:
        return None  # Let the normal relation tool handle a literal name.
    others = {e.object if e.subject == name else e.subject for e in definitions}
    if len(others) != 1:
        return []
    other = others.pop()
    linked = _lookup(reader, prefix, other)
    if linked is None or any(e.verb == "alias" and e not in definitions for e in linked):
        return []

    def relevant(e, person):
        return (
            (e.verb == verb or (verb == "救了" and e.verb in {"救下", "救出"}))
            and e.item == item
            and (e.subject == person or (verb == "同行" and e.object == person))
        )

    direct = [e for e in records if relevant(e, name)]
    indirect = [e for e in linked if relevant(e, other)]
    if len(direct) + len(indirect) != 1:
        return []
    return direct or [definitions[0], *indirect]


PASSIVE = re.compile(
    r"(?:最近一次|最近|最后一次|最后)[，,]?谁(?:接过|收到|拿到|接收)了?(?P<item>[\w·]{1,16})"
)
CURRENT = re.compile(r"[\w·]{1,16}(?:现在|目前|如今)(?:还)?(?:在谁手里|由谁保管|谁拿着)")


@dataclass(frozen=True)
class Request:
    term: str
    verb: str
    item: str = ""
    sequence: bool = False
    by_item: bool = False


def request(question, anchor=""):
    q = question.strip().removeprefix("请问").lstrip("，, ").rstrip("？?呢")
    if m := PASSIVE.fullmatch(q):
        item = normalize_item(m["item"])
        return Request(item, "给", item, by_item=True)
    if m := ITEM_QUESTION.fullmatch(q):
        item = normalize_item(m["item"])
        if item in {"", "它", "这件物品"}:
            item = normalize_item(anchor)
        return Request(item, m["verb"], item, m["when"] in {"先后", "依次"}, True) if item else None
    item = ""
    if m := HELP_QUESTION.fullmatch(q):
        name, verb = m.groups()
    elif m := WITH_QUESTION.fullmatch(q):
        name, verb = m[1], "同行"
    elif m := GIVE_QUESTION.fullmatch(q):
        name, item, verb = m.groups()
        item = normalize_item(item)
    else:
        return None
    if name in {"", "他", "她", "此人"}:
        name = anchor
    if "的" in name or "用化名" in name:
        return None
    return Request(name, verb, item) if name else None


def recall(reader, prefix, query):
    """None delegates to normal search. An empty proof cannot establish a unique answer."""
    if query.by_item:
        return _transfers(reader, prefix, query.item, query.verb, query.sequence)
    return _person(reader, prefix, query.term, query.verb, query.item)


def visible_records(prefix, term):
    """When indexing lags, ordinary literal search may establish its own proof."""
    for a, b in prefix.matching_passages((term,), (term,)):
        for event in extract_events(prefix.text, a, b):
            if event.verb == "ambiguous" or term in (event.subject, event.object, event.item):
                yield event
