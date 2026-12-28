"""Search within the read prefix, then validate only the supplied time evidence."""

import re

from ...contracts import ReviewResult
from ...language import DENY, UNCERTAIN, label

TIME = re.compile(
    r"(?:[01]?\d|2[0-3])[:：][0-5]\d|"
    r"(?:[01]?\d|2[0-3]|[零〇一二两三四五六七八九十]{1,3})(?:点|时(?!间|候))"
)
STAMP = re.compile(
    rf"(?:凌晨|清晨|上午|中午|下午|晚上)?(?:{TIME.pattern})"
    r"(?:半|一刻|三刻|[零〇一二两三四五六七八九十\d]{1,3}分?)?"
)
TIME_COMPLEMENT = re.compile(rf"(?:时间|时刻|钟点)(?:是|为|在|[：:])\s*{STAMP.pattern}整?[。；！]?")
UNCONFIRMED = re.compile(
    "并非|并未|没有|未曾|不是|并不|从未|[未没][在于到]|如果|假如|打算|计划|预计|已撤回|尚未|未能|未获证实|传闻|传说|据称|据传|可能|怀疑|未必"
)
CLOCK = re.compile("时钟|挂钟|闹钟|座钟|钟表|钟|怀表|手表|腕表")
READING = r"(?:仍旧|依然|还|仍)?(?:停在|停于|指着|指向|定格在|显示|走到|读数为)"
SOURCE_END = re.compile(r"记载|记录|注明|标注|显示|写着|[上中里的所，,？?]")
COMPARE = re.compile("相符|一致|吻合|相同|矛盾|对得上|冲突|相差|区别|差别|对比")


def _number(value):
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        tens, ones = value.split("十", 1)
        if len(tens) > 1 or len(ones) > 1 or tens not in digits or ones not in digits:
            return None
        return 10 * digits.index(tens or "一") + digits.index(ones or "零")
    if all(c in digits for c in value):
        return int("".join(str(digits.index(c)) for c in value))
    return None


def minutes(stamp):
    """Compare clock readings at minute precision, preserving the original quotations."""
    match = re.fullmatch(
        r"(凌晨|清晨|上午|中午|下午|晚上)?([零〇一二两三四五六七八九十\d]+)[点时:：]"
        r"(半|一刻|三刻|[零〇一二两三四五六七八九十\d]+)?分?",
        stamp,
    )
    if not match:
        return None
    day, hour, minute = match.groups()
    hour = _number(hour)
    special = {"一刻": 15, "半": 30, "三刻": 45}
    minute = special[minute] if minute in special else _number(minute or "零")
    if hour is None or hour >= 24 or minute is None or minute >= 60:
        return None
    if day in {"中午", "下午", "晚上"} and hour < 12:
        hour += 12
    return 60 * hour + minute


def _readings(line):
    return [minutes(stamp) for stamp in STAMP.findall(line)]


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


def _event_text(text, stamp=TIME):
    # Keep the subject and action adjacent even when a timestamp separates them.
    text = stamp.sub("", text)
    return re.sub(r"凌晨|上午|下午|晚上|在|于|为|的|了", "", text)


def _matches(event, text, stamp=TIME):
    normalized = _event_text(text, stamp)
    return len(event) >= 2 and all(event[i : i + 2] in normalized for i in range(len(event) - 1))


def _timed_event(parts, line):
    # A bare clock attribute can finish the preceding clause. Never associate
    # another event's timestamp merely because it occurs in the same sentence.
    clauses = re.split("[，,]", line)
    for index, clause in enumerate(clauses):
        if not all(_matches(part, clause, STAMP) for part in parts):
            continue
        if TIME.search(clause):
            return True
        if (
            index + 1 < len(clauses)
            and TIME_COMPLEMENT.fullmatch(clauses[index + 1])
            and _event_text(clause).endswith(tuple(parts))
            and not DENY.search(clause)
            and "未" not in clause
        ):
            return True
    return False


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
        if left not in first or left in second or (term not in first and term not in second):
            return False
        parts = event.split("的")
    else:
        description = re.fullmatch(r"(.+?)的(.+?)(?:时间|时刻)", left)
        if not description or term not in first or term not in second:
            return False
        parts = list(description.groups())
    return all(_timed_event(parts, text) for text in (first, second))


def _comparisons(term, sources, sentences):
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


def _unique_path(term, sources, reliable):
    """Conflict among readings of the same source invalidates every candidate pair."""
    pairs = _comparisons(term, sources, reliable)
    path, readings = next(pairs, ([], ()))
    if path:
        # The sources may disagree with each other, but a model must not be
        # able to hide contradictory readings of the same source by omission.
        values = [_readings(line) for line in readings]
        if any(len(value) != 1 or value[0] is None for value in values):
            return None
        for _, other in pairs:
            if [_readings(line) for line in other] != values:
                return None
    return path


def assess(term, question, sentences, by_span):
    """Check opposing records independently, including when one side is still missing."""
    sources = time_sources(question)
    if not sources:
        return ReviewResult("unverified")
    left, right, event = sources
    if left == right:
        return ReviewResult("unverified")
    reliable = [
        (span, line)
        for span, line in sentences
        if not UNCONFIRMED.search(line) and not UNCERTAIN.search(line)
    ]
    leads = []
    for side in (left, right):
        values = set()
        for span, line in reliable:
            if side not in line or label(line) in {"REPORTED", "GUESS"}:
                continue
            if not event or not _timed_event(event.split("的"), line):
                continue
            stamps = _readings(line)
            if None in stamps:
                return ReviewResult("unverified")
            values.update(stamps)
            if len(stamps) == 1:
                leads.append(span)
        if len(values) > 1:
            return ReviewResult("conflict")
    path = _unique_path(term, sources, reliable)
    if path is None:
        return ReviewResult("conflict")
    if path:
        return path
    if not leads:
        return ReviewResult("unverified")
    return ReviewResult(
        "missing_fact",
        missing_facts=("time_source",),
        source_ids=(by_span[leads[0]],),
        allowed_actions=("search",),
    )
