"""Search within the read prefix, then validate only the supplied time evidence."""

import re

from .inference import Action
from .rules import label

TIME = re.compile(
    r"(?:[01]?\d|2[0-3])[:：][0-5]\d|"
    r"(?:[01]?\d|2[0-3]|[零〇一二两三四五六七八九十]{1,3})(?:点|时(?!间|候))"
)
STAMP = re.compile(
    rf"(?:凌晨|清晨|上午|中午|下午|晚上)?(?:{TIME.pattern})"
    r"(?:半|一刻|三刻|[零〇一二两三四五六七八九十\d]{1,3}分?)?"
)
UNCONFIRMED = re.compile(
    "并非|并未|没有|未曾|不是|并不|从未|没[在于到]|如果|假如|打算|计划|预计|已撤回"
)
CLOCK = re.compile("时钟|挂钟|闹钟|座钟|钟表|钟|怀表|手表|腕表")
READING = r"(?:仍旧|依然|还|仍)?(?:停在|停于|指着|指向|定格在|显示|走到|读数为)"
SOURCE_END = re.compile(r"记载|记录|注明|标注|显示|写着|[上中里的所，,？?]")
COMPARE = re.compile("相符|一致|吻合|相同|矛盾|对得上|冲突|相差|区别|差别|对比")


def comparison(question):
    return bool(re.search("时间|时刻(?!表)|几点|钟点", question) and COMPARE.search(question))


def time_sources(question):
    sides = re.split("[和与跟同]", question, maxsplit=1)
    if len(sides) != 2:
        return None
    left, right = sides
    source = SOURCE_END.split(right, maxsplit=1)[0]
    if not left or not 2 <= len(source) <= 24:
        return None
    # Derive the event from the question, never from a partially matching quote.
    clause = re.split("时间|时刻|几点|钟点", right[len(source) :], maxsplit=1)
    event = clause[0] if len(clause) > 1 else ""
    event = re.sub(r"^(?:所?记载|记录|标注|显示|写着|[上中里的，,])+", "", event).strip("为是的")
    return left, source, event


def followup(session, ids):
    """Use a clock or event literally present in a retrieved source."""
    term = session.tools.term
    sources = time_sources(session.question)
    if not sources:
        return None
    left, source, event = sources
    for eid in ids:
        quote = session.quote(eid)
        if term not in quote or UNCONFIRMED.search(quote):
            continue
        clock = CLOCK.search(quote)
        if clock and clock[0] != term and not TIME.search(quote):
            clue = clock[0]
        elif (
            event
            and TIME.search(quote)
            and label(quote) not in {"REPORTED", "GUESS"}
            and (left in quote or source in quote)
        ):
            clue = next(
                (
                    event[i : i + 2]
                    for i in range(len(event) - 1)
                    if event[i : i + 2] != term and event[i : i + 2] in quote
                ),
                None,
            )
        else:
            continue
        if clue and re.fullmatch(r"[\w·]+", clue):
            return Action(tool="search", source=eid, term=clue)
    return None


def lookup_comparison(session):
    """Allow one follow-up anchored in a previously retrieved quote."""
    step = session.execute(Action(tool="search"))
    if session.remaining and (action := followup(session, step["ids"])):
        session.execute(action)
    return list(session.spans.values())


def _event_text(text):
    # Keep the subject and action adjacent even when a timestamp separates them.
    text = STAMP.sub("", text)
    return re.sub(r"凌晨|上午|下午|晚上|在|于|为|的|了", "", text)


def _matches(event, text):
    normalized = _event_text(text)
    return len(event) >= 2 and all(event[i : i + 2] in normalized for i in range(len(event) - 1))


def _related(claim, record, event):
    if event:
        # Normalise a small set of equivalent descriptions of the same event.
        def normalize(text):
            return re.sub("被淹|没入水面", "淹没", _event_text(text))

        return _matches(event, normalize(claim)) and _matches(event, normalize(record))
    # A witness may describe the event without naming it in the question.
    detail = re.split(r"停下时|停在|停于|指向", claim)[-1]
    detail = re.sub(r"(\w)刚开", r"开\1", detail)
    return any(word in record for word in re.findall(r"(?=(\w\w))", detail))


def _direct_match(left, event, term, first, second):
    # A comparison may name two documents, or describe the event before
    # the conjunction ("包裹的寄出时间和邮局记录一致吗").
    if event:
        if left not in first or (term not in first and term not in second):
            return False
        parts = event.split("的")
    else:
        description = re.fullmatch(r"(.+?)的(.+?)(?:时间|时刻)", left)
        if not description or term not in first or term not in second:
            return False
        parts = list(description.groups())
    return all(_matches(part, text) for part in parts for text in (first, second))


def _comparisons(term, question, sentences):
    sources = time_sources(question)
    if not sources:
        return
    left, source, event = sources
    readings = [
        (span, text)
        for span, text in sentences
        if TIME.search(text) and label(text) not in {"REPORTED", "GUESS"}
    ]
    records = [(span, text) for span, text in readings if source in text]
    for second, record in records:
        for claim, text in sentences:
            clock = CLOCK.search(text)
            if not clock or term not in text or not re.search("说|转述|听闻|据称", text):
                continue
            if claim == second or not _related(text, record, event):
                continue
            pattern = re.compile(
                re.escape(clock[0])
                + r"(?:的?指针)?"
                + READING
                + r"(?:了|为|是)?\s*(?:凌晨|上午|下午|晚上)?"
                + rf"(?:{TIME.pattern})"
            )
            # Candidates arrive in source order. Prefer the latest explicit
            # reading when an earlier paragraph repeats the same observation.
            for first, reading in reversed(readings):
                if first not in {claim, second} and pattern.search(reading):
                    yield [claim, first, second], (reading, record)
        for first, text in readings:
            if first == second or source in text:
                continue
            if _direct_match(left, event, term, text, record):
                yield [first, second], (text, record)


def compare_times(term, question, sentences, *, unique=False):
    """Require two sources for the same event. None signals a conflict in the pool."""
    if unique:
        sentences = [(span, line) for span, line in sentences if not UNCONFIRMED.search(line)]
    pairs = _comparisons(term, question, sentences)
    path, readings = next(pairs, ([], ()))
    if unique and path:
        # The sources may disagree with each other, but a model must not be
        # able to hide contradictory readings of the same source by omission.
        values = [STAMP.findall(line) for line in readings]
        if any(len(value) != 1 for value in values):
            return None
        for _, other in pairs:
            if [STAMP.findall(line) for line in other] != values:
                return None
    return path
