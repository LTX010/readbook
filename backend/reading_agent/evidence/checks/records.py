"""Cross-check an event across time records, including an explicitly kept schedule."""

import re

from .comparison import TIME
from .discourse import reliable
from .joins import NUM
from .joint import nearby
from .references import unique

SOURCES = re.compile(
    r"([\w·]{2,12})[和与跟]([\w·]{2,12}?)对(?:于)?(最后一次|最后|末次|首次|第一次)?"
    r"([\w·]{2,10}?)(?:时间|时刻)的(?:记载|记录|说法)(?:有什么|有何|是否|哪里)?(?:矛盾|冲突|一致|相符|相同)吗?"
)
REPORT = r"(?:上|中)?(?:却|还|也)?(?:写着|写明|记着|记录|记载|注明|显示|标注)(?:了|为)?"
OPERATION = r"(?:运转|运行|试运行|试车)"
INTERRUPT = re.compile(
    r"从([\w·]{2,10}?)开始到(?:首次|第一次|头一次)(暂停|停止|中断|停下|停机|停播)"
    r"(?:一共)?(?:用了|过了|经过|相隔|间隔)(?:多少分钟|几分钟|多久|多长时间)"
)
MIDNIGHT = re.compile(rf"(?:午夜|零点|子夜)(?:过后|之后|后){NUM}分钟")
CLOCK = rf"(?:(?:当日|当晚|当天|那天|今日|昨天|昨日)?(?:清晨|上午|中午|下午|晚上|凌晨)?(?:{TIME.pattern})(?:半|{NUM}分)?)"


def time_clauses(quotes):
    for span, line in quotes.items():
        for sentence in re.split("[。；！]", line):
            if reliable(sentence) and len(TIME.findall(sentence)) == 1:
                yield span, sentence


def source_times(q, quotes):
    """Match the same subject, action and time qualifier on each side."""
    ask = SOURCES.fullmatch(q)
    if not ask:
        return None
    left, right, ordinal, event = ask.groups()
    if left == right:
        return []
    last = ordinal in {"最后一次", "最后", "末次"}
    rank = r"(?:最后一次|最后|末次)" if last else r"(?:首次|第一次|头一次)" if ordinal else ""
    first = re.compile(
        rf"^{left}{REPORT}([\w·]{{2,12}}?)(?:的)?{rank}{event}(?:时间|时刻)?(?:是|在|为|于)?{CLOCK}$"
    )
    timed = list(time_clauses(quotes))
    paths = []
    for a, x in timed:
        m = first.fullmatch(x)
        if not m:
            continue
        subject = m[1]
        # A further occurrence can challenge a purported last one. It is
        # not evidence for the first occurrence or for a different event.
        predicate = OPERATION if event in {"运行", "运转"} else event
        other = rf"(?:{subject}{right}{REPORT}|{right}{REPORT}{subject})"
        repeats = rf"|(?:在|于)?{CLOCK}(?:还有一次|又一次|再次|仍在){predicate}" if last else ""
        comparison = re.compile(
            rf"{other}(?:{rank}{event}(?:时间|时刻)?(?:是|在|为|于)?{CLOCK}|"
            rf"(?:在|于)?{CLOCK}{rank}{event}{repeats})"
        )
        paths.extend((a, b) for b, y in timed if comparison.fullmatch(y))
    return unique(paths)


def scheduled_interval(q, quotes, text):
    """A timetable alone cannot attest the actual start or the first interruption."""
    ask = INTERRUPT.fullmatch(q)
    if not ask:
        return None
    event, stop = ask.groups()
    schedule = re.compile(
        rf"(?:表|单|通知|通告|公告|计划|安排|预定|原定)[^。；！]{{0,24}}(?:{TIME.pattern})(?:时)?(?:开始{event}|{event}开始)"
    )
    actual = re.compile(
        rf"(?:^|[，。；])(?P<day>当日|当天|当晚|这天|那天|那晚|今晚)?{event}(?:准时|准点|按时|如期|按计划)开始"
    )
    mark = rf"(?:首次|第一次|头一次){stop}"
    when = rf"(?:{CLOCK}|{MIDNIGHT.pattern})"
    explicit = re.compile(
        rf"(?:^|[。；])(?:{event}(?:在|于)?{when}{mark}|{when}[，,]?{event}{mark})"
    )
    paths = []
    for a, x in quotes.items():
        if not reliable(x) or not schedule.search(x) or len(TIME.findall(x)) != 1:
            continue
        for b, y in quotes.items():
            kept = actual.search(y)
            if a >= b or not kept or not reliable(y) or re.search("改期|延迟|推迟|取消", y):
                continue
            for c, z in quotes.items():
                if (
                    c <= b
                    or not reliable(z)
                    or len(TIME.findall(z)) + len(MIDNIGHT.findall(z)) != 1
                ):
                    continue
                day = kept["day"]
                # One short intervening action is admissible. Only use the
                # gap to invalidate continuity, never to supply a missing fact.
                local = (
                    day
                    and nearby(text, b, c)
                    and not re.search(
                        r"开始|暂停|停止|中断|停机|停播|次日|隔天|次晚|第二天|翌日|换场|改期",
                        text[b[1] : c[0]],
                    )
                    and re.match(
                        rf"^{when}[，,](?:[^。；]{{1,32}}(?:停止|暂停|中断|停下)[^。；]{{0,5}}。)?这是{day}{mark}",
                        z,
                    )
                )
                if explicit.search(z) or local:
                    paths.append((a, b, c))
    return unique(paths)
