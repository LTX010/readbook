"""Bounded offline lookup for questions comparing two named time sources."""

import re

from .evidence import COMPARISON, NUMBER, topic_words
from .inference import Action

TIME = re.compile(
    r"(?:[01]?\d|2[0-3])[:：][0-5]\d|"
    r"(?:[01]?\d|2[0-3]|[零〇一二两三四五六七八九十]{1,3})(?:点|时(?!间|候))"
)
READING = r"(?:停在|停于|指着|指向|定格在|显示|走到|读数为)"
SOURCE_END = re.compile(r"记载|记录|注明|标注|显示|写着|[上中里的所，,？?]")


def time_sources(question):
    """Recognize an explicit comparison, such as '车票和时刻表上列车到站时间一致吗？'."""
    if not COMPARISON.search(question) or not re.search("时刻(?!表)|时间|几点|钟点", question):
        return None
    sides = re.split("[和与跟]", question, maxsplit=1)
    if len(sides) != 2:
        return None
    left, right = sides
    source = SOURCE_END.split(right, maxsplit=1)[0]
    if left and 2 <= len(source) <= 24:
        return left, source
    return None


def _subject(left, statement, anchor):
    # Use the longest subject actually present before a reading verb in the quote.
    # This also covers reversed word order, e.g. “停表” and “表停在…”.
    for match in re.finditer(READING, statement):
        pos = match.start()
        for n in range(min(24, pos), 0, -1):
            term = statement[pos - n : pos]
            if (
                term in left
                and term != anchor
                and term.isalnum()
                and term not in {"它", "他", "她", "的"}
            ):
                return term
    return None


def _events(text):
    # A shared time or reporting verb alone does not connect two events.
    content = re.sub(
        r"时间|时刻(?!表)|记载|记录|显示|据说|听说|说法|写着|凌晨|上午|下午|晚上", " ", text
    )
    return topic_words(re.sub(NUMBER, " ", content))


def _reading(subject, text):
    pattern = (
        re.escape(subject)
        + r"(?:仍旧|依然|还|仍)?"
        + READING
        + r"(?:了|为|是)?\s*(?:凌晨|上午|下午|晚上)?"
        + rf"(?:{TIME.pattern})"
    )
    return re.search(pattern, text)


def _direct_match(text, source, required, anchor):
    return source in text and anchor in text and TIME.search(text) and required <= _events(text)


def compare_times(session, left, source):
    """Pair explicit timestamps or follow an attributed statement to its instrument."""
    first = session.execute(Action(tool="search"))
    anchor = session.tools.term
    quotes = {eid: session.quote(eid) for eid in first["ids"]}
    records = {eid: text for eid, text in quotes.items() if source in text and TIME.search(text)}
    topics = _events(session.question.replace(left, " ").replace(source, " "))
    for eid, statement in quotes.items():
        if source in statement:
            continue
        events = _events(statement)
        if TIME.search(statement):
            if not (topic_words(left) & events or (anchor in left and anchor in statement)):
                continue
            # Match the event as well as the entity (e.g. arrival vs departure).
            required = topics & events
            if not required:
                continue

            # The reader can select either source or a shared event.
            needed_anchor = "" if anchor in statement else anchor
            for rid, text in records.items():
                if _direct_match(text, source, required, needed_anchor):
                    return session.select([eid, rid])
            # The second document may be far from the selected first document.
            clues = sorted(required - {anchor}, key=statement.index)
            if clues and session.remaining and anchor in statement:
                step = session.execute(Action(tool="search", source=eid, term=clues[0]))
                for rid in step["ids"]:
                    if _direct_match(session.quote(rid), source, required, needed_anchor):
                        return session.select([eid, rid])
                return []
            continue

        if anchor not in statement or not session.remaining:
            continue
        subject = _subject(left, statement, anchor)
        if not subject:
            continue
        # A witness may link the instrument to the event without giving a time.
        # Look up the literal subject using the same evidence and scope checks.
        related = []
        for rid, text in records.items():
            shared = events & _events(text)
            if shared and (topics & events) <= shared:
                related.append((len(shared), rid))
        strength, record = max(related, default=(0, None))
        if not strength:
            continue
        step = session.execute(Action(tool="search", source=eid, term=subject))
        for rid in step["ids"]:
            if rid not in (eid, record) and _reading(subject, session.quote(rid)):
                return session.select([eid, record, rid])
        return []
    return []
