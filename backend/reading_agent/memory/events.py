"""Recall literal events from one book without linking identities across read scopes."""

import itertools
import re
from dataclasses import dataclass
from typing import NamedTuple

from ...text import HEADING, sentences
from ..guardrails.budget import MAX_QUOTES
from ..language import DENY, UNCERTAIN, VERBS, label, normalize_item
from .claim_context import QuoteIndex, complete_statement
from .claim_rules import (
    NAME,
    RETRACTION,
    SEQUENCE,
    UNCERTAIN_TRANSFER,
    denial,
    time_conflict,
    transfer,
)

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


def _parse(line):
    # Only literal, affirmative clauses establish events. Mark ambiguous names separately
    # so they can veto a join even when the conflicting passage isn't a selected quote.
    clause = SEQUENCE.sub("", line.rstrip("。！!"))
    if label(line) != "QUOTE" or UNCERTAIN.search(line) or UNCLEAR.search(line):
        return None
    if denied := denial(clause):
        return denied
    if AMBIGUOUS.search(line):
        return "", "ambiguous", "", ""
    if DENY.search(line):
        return None
    if m := ALIAS.fullmatch(clause):
        return m[1], "alias", m[2], ""
    if m := REAL.fullmatch(clause):
        return m[2], "alias", m[1], ""
    if delivery := transfer(clause):
        return delivery
    if m := HELP.fullmatch(clause):
        return m[1], m[2], m[3], ""
    if m := WITH.fullmatch(clause):
        return m[1], "同行", m[2], ""
    return None


def _claim(line):
    parsed = _parse(line)
    if not parsed:
        return None
    actor, verb, target, _ = parsed
    if verb != "ambiguous" and (actor == target or actor in UNNAMED or target in UNNAMED):
        return None
    return parsed


def _extract(text, start, end, quotes):
    for a, b in sentences(text, start, end):
        if HEADING.fullmatch(text, a, b):
            continue
        for part in re.finditer(r"[^。！？!?]+[。！？!?]+", text[a:b]):
            line = part[0].lstrip()
            claim = _claim(line)
            if not claim:
                continue
            right = a + part.end()
            left = right - len(line)
            if complete_statement(text, left, right, end, quotes):
                yield Event(left, right, end, *claim)


def extract_events(text, start, end, *, quotes: QuoteIndex | None = None):
    """Reuse a book's quote checkpoints, consulting only text visible to this block."""
    if not 0 <= start <= end <= len(text):
        raise ValueError("Invalid event block")
    yield from _extract(text, start, end, quotes if quotes is not None else QuoteIndex())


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
    if (record := transfer(line.rstrip("。！!"))) and record[3] == term:
        return True
    name = re.escape(term)
    return re.search(
        rf"(?:同名的?|重名的?|另一个|另一位|两位|两个|也叫)(?:名叫|叫做|叫)?{name}"
        rf"|{name}(?:也?有|是|与.{{1,6}})?(?:同名|重名)"
        r"|并非.{0,8}的化名|化名(?:并非|不是)",
        line,
    )


class InvalidEvent(ValueError):
    """An indexed fact failed independent source verification."""


def _lookup(reader, prefix, term, quotes, candidates=None):
    ambiguous = False
    records = set()
    stream = _visible(prefix, term, quotes) if reader is visible_records else reader(prefix, term)
    for event in stream:
        if (
            not all(type(n) is int for n in event[:3])
            or not 0 <= event.start < event.end <= event.max_input_end <= prefix.scope.cursor
        ):
            raise InvalidEvent("invalid range")
        if not complete_statement(prefix.text, event.start, event.end, event.max_input_end, quotes):
            raise InvalidEvent("incomplete statement")
        line = prefix.text[event.start : event.end]
        if _claim(line) != event[3:]:
            raise InvalidEvent("unverified indexed event")
        if event.verb == "ambiguous":
            if not _conflicts(term, line):
                continue
            ambiguous = True
            if candidates is None:
                return None
        elif term not in (event.subject, event.object, event.item):
            raise InvalidEvent("unverified indexed event")
        records.add(event)
        # Keep only source-checked observations. One overflow entry suffices
        # to signal that the conflict could not fit in the candidate budget.
        if candidates is not None and len(candidates) <= MAX_QUOTES:
            candidates.add(event)
    if ambiguous:
        return None
    return sorted(records)


def actor_events(reader, prefix, term, *, candidates=None):
    records = _lookup(reader, prefix, term, QuoteIndex(), candidates)
    if records is None:
        return None
    return [
        e
        for e in records
        if term in (e.subject, e.object) and e.verb not in {"alias", RETRACTION, UNCERTAIN_TRANSFER}
    ]


def _transfers(reader, prefix, item, verb, all_steps, candidates):
    quotes = QuoteIndex()
    records = _lookup(reader, prefix, item, quotes, candidates)
    path = [e for e in records or () if e.item == item]
    if not path or any(e.verb == UNCERTAIN_TRANSFER for e in path):
        return []
    for first, second in itertools.pairwise(path):
        if first.object != second.subject or time_conflict(
            prefix.text[first.start : first.end], prefix.text[second.start : second.end]
        ):
            return []
    if all_steps and not 2 <= len(path) <= 3:
        return []
    selected = path if all_steps else path[-1:]
    allowed = {"交给", "转交给"} if verb == "交给" else {verb}
    if verb not in {"到", "给"} and any(e.verb not in allowed for e in selected):
        return []
    # Connecting two identical spellings across chapters requires a unique recipient.
    for person in dict.fromkeys(e.object for e in path[:-1]):
        related = set() if candidates is not None else None
        if _lookup(reader, prefix, person, quotes, related) is None:
            if candidates is not None:
                candidates.update(related)
            return []
    return selected


def _person(reader, prefix, name, verb, item, candidates):
    quotes = QuoteIndex()
    records = _lookup(reader, prefix, name, quotes, candidates)
    if records is None:
        return []
    definitions = [e for e in records if e.verb == "alias"]
    if not definitions:
        return None  # Let the normal relation tool handle a literal name.
    others = {e.object if e.subject == name else e.subject for e in definitions}
    if len(others) != 1:
        return []
    other = others.pop()
    linked = _lookup(reader, prefix, other, quotes, candidates)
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
    if indirect and any(
        e.verb == RETRACTION and {e.subject, e.object} == {name, other} for e in records
    ):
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


def recall(reader, prefix, query, *, candidates=None):
    """None delegates to normal search. An empty proof cannot establish a unique answer."""
    if query.by_item:
        return _transfers(reader, prefix, query.item, query.verb, query.sequence, candidates)
    return _person(reader, prefix, query.term, query.verb, query.item, candidates)


def visible_records(prefix, term):
    """When indexing lags, ordinary literal search may establish its own proof."""
    yield from _visible(prefix, term, QuoteIndex())


def _visible(prefix, term, quotes):
    for a, b in prefix.matching_passages((term,), (term,)):
        for event in _extract(prefix.text, a, b, quotes):
            if event.verb == "ambiguous" or term in (event.subject, event.object, event.item):
                yield event
