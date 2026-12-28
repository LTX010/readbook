"""Bind an inscription to the very object identified by a relative clause."""

import re
from dataclasses import dataclass

from ...contracts import ReviewResult
from ...language import UNCERTAIN
from .discourse import PICKUP_ACTION, Span, named, reliable
from .references import NAME, ambiguous_name, touching
from .speech import unreliable_frame

ACTION = rf"(?:{PICKUP_ACTION}|抽出|取到|摸到|打开|翻开)"
UNIT = r"[张块件把封枚个本份只台支幅面条卷片]"
REQUEST = re.compile(
    rf"(?P<actor>{NAME})?(?P<action>{ACTION})的(?:[这那]一?{UNIT})?"
    r"(?P<kind>[\w·]{1,12}?)的?[，,]?(?P<face>背面|反面|正面|封面|封底|上面|表面|底部|上)"
    r"(?P<mark>写|刻|印|画|绘|绣|贴|题|标注)(?:了|着|有|的(?:是)?)?什么(?:内容)?"
)
DENIAL = r"(?:并未|从未|并?没有|未曾|不曾|没|未|不)"
EVENT = re.compile(
    rf"(?P<who>{NAME})(?:也|又|随后|后来)?(?:(?:从|在)[\w·]{{1,8}}?[里上内中下旁边])?"
    rf"(?P<denial>{DENIAL})?(?P<action>{ACTION})了?(?:[一这那]{UNIT})?(?P<item>[\w·]{{1,16}})"
)
MULTIPLE = re.compile(
    rf"(?:^|另)[两二三四五六七八九十几多\d]+{UNIT}|和|与|或者|以及|另外|另一|分别|又"
)


@dataclass(frozen=True)
class Clause:
    span: Span
    bounds: Span
    words: str
    affirmative: bool


def _clauses(quotes):
    # Keep original offsets for ellipsis. Skipping a question, another object,
    # or an unobserved chapter heading must never manufacture adjacency.
    for span, quote in sorted(quotes.items()):
        for sentence in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]?", quote):
            start = span[0] + sentence.start()
            factual = reliable(sentence[0]) and not UNCERTAIN.search(sentence[0])
            for part in re.finditer(r"[^，,]+[，,]?", sentence[0]):
                bounds = start + part.start(), start + part.end()
                certain = factual and not unreliable_frame(sentence[0][: part.start()])
                yield Clause(span, bounds, part[0].strip().rstrip("，,。！!；;"), certain)


def _origin(request, clauses, quotes):
    events = []
    for clause in clauses:
        event = EVENT.fullmatch(clause.words)
        if not event or not event["item"].endswith(request["kind"]):
            continue
        if event["denial"] or clause.affirmative:
            events.append((clause, event))
    matches = [
        (source, event)
        for source, event in events
        if (not request["actor"] or request["actor"] == event["who"])
        and request["action"] == event["action"]
        and not event["denial"]
    ]
    if not matches:
        return ReviewResult("unverified")
    source, event = matches[0]
    actor, item = event["who"], event["item"]
    if not named(actor) or not named(item) or MULTIPLE.search(item):
        return ReviewResult("unverified")
    duplicate = re.compile(rf"(?:另(?:外)?一|[两二三四五六七八九十几多\d]+){UNIT}{item}")
    if len(matches) != 1 or any(
        ambiguous_name(actor, line) or duplicate.search(line) for line in quotes.values()
    ):
        return ReviewResult("conflict")
    for other, competing in events:
        if other == source:
            continue
        if competing["denial"]:
            if (
                competing["who"] == actor
                and competing["action"] == event["action"]
                and item.endswith(competing["item"])
            ):
                return ReviewResult("conflict")
        elif competing["item"] == item:
            return ReviewResult("conflict")
    return source, item


def assess(question, quotes, text):
    """Require both the pickup and a definite mark on the requested surface."""
    request = REQUEST.match(question)
    if not request:
        return None
    if request.end() != len(question):
        return ReviewResult("unverified")
    clauses = list(_clauses(quotes))
    origin = _origin(request, clauses, quotes)
    if isinstance(origin, ReviewResult):
        return origin
    source, item = origin
    verb = request["mark"]
    marking = re.compile(
        rf"(?P<subject>[\w·]{{0,20}}?)的?{request['face']}(?:"
        rf"(?P<denial>(?:什么[也都])?{DENIAL}{verb}.*|{verb}的并?不是.*|是?空白的?)|"
        rf"{verb}(?:着|有|了|的是)[：:]?"
        r"(?P<value>[\w·]{1,64}|“[\w·]{1,64}”|「[\w·]{1,64}」))"
    )
    answers = {}
    for clause in clauses:
        mark = marking.fullmatch(clause.words)
        if not mark:
            continue
        subject = re.sub(rf"^(?:[这那]一?{UNIT}|该)", "", mark["subject"])
        # Only a repeated full description can bridge a chapter or a gap.
        if subject != item and not (
            subject in {"", "它", request["kind"]} and touching(text, source.bounds, clause.bounds)
        ):
            continue
        if mark["denial"]:
            return ReviewResult("conflict")
        if not clause.affirmative:
            continue
        value = mark["value"].strip("“”「」")
        if re.search("什么|不详|未知|看不清|模糊|几个字", value):
            continue
        answers.setdefault(value, clause)
    if len(answers) > 1:
        return ReviewResult("conflict")
    if not answers or (answer := next(iter(answers.values()))).bounds < source.bounds:
        return ReviewResult("unverified")
    return sorted({source.span, answer.span})
