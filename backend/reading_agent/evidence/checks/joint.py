"""Identify linked records within a single authorized candidate set."""

import re

from ...language import DENY, label
from .joins import nearby
from .numeric import bid_answer, measurement_answer


def adjacent_name(term, question, quotes, text):
    """A quoted name needs an immediately preceding question about this person."""
    if not re.search("真名|本名|全名", question):
        return None
    candidates = []
    for anchor, statement in quotes.items():
        if (
            term not in statement
            or "？" not in statement
            or not re.search("真名|本名|全名", statement)
        ):
            continue
        for span, reply in quotes.items():
            if (
                term not in reply
                and nearby(text, anchor, span)
                and not text[anchor[1] : span[0]].strip()
                and re.search(r"[“「].{0,18}(?:名叫|叫做|是叫|姓\w{1,2}[，,]?名)[\w·]{1,8}", reply)
                and not DENY.search(reply)
                and label(reply) not in {"GUESS", "REPORTED"}
            ):
                candidates.append((anchor, span))
    if not candidates:
        return None
    return list(candidates[0]) if len(candidates) == 1 else []


def reported_event(term, question, quotes, text):
    """A reference to a legend or report alone does not prove the event it describes."""
    if not re.search("传说|据说|记载|传闻", question):
        return None
    event = re.search(r"([\w]{2})过(?:什么|哪种|哪些|哪位)", question)
    if not event:
        return None
    verb = event[1]
    target = re.sub(r"^(?:级别|等级|种类)的", "", question[event.end() :].strip("？?"))

    def describes_event(line):
        if DENY.search(line) or label(line) == "GUESS":
            return False
        return bool(re.search(re.escape(verb) + r"过?[^，。？！]{1,32}" + re.escape(target), line))

    for first, quote in quotes.items():
        if term not in quote:
            continue
        if describes_event(quote):
            return [first]
        # Require an explicit demonstrative, no intervening text, and a
        # declarative clause. Avoid combining mere co-occurrences in a chapter.
        for second, reply in quotes.items():
            if not nearby(text, first, second) or text[first[1] : second[0]].strip():
                continue
            if re.match(r"[“「]?(?:这东西|此物|此人|该物|它|他|她)[，,]?", reply) and (
                describes_event(reply) and label(reply) == "QUOTE"
            ):
                return [first, second]
    return []


def action_cost(term, question, quotes, text):
    """A description of harm to the target does not establish a cost to the actor."""
    action = re.search(r"(施展|发动|使用|施放|施行|启动)(?:了)?" + re.escape(term), question)
    if not action or not re.search("代价|损失|牺牲", question):
        return None
    verb = action[1]
    actor_cost = re.compile(
        rf"{verb}(?:者|之人|的人)[^，。；！？]{{0,16}}?"
        r"(?:失去|丧失|耗尽|牺牲|消耗|损失|散去|折损|付出|损耗|反噬|减寿)"
    )
    candidates = []
    for span, line in quotes.items():
        if not actor_cost.search(line) or label(line) in {"GUESS", "REPORTED"}:
            continue
        if re.search("无需|不必|不会|不需|没有|不是|未曾|敌人|对手|使人|目标|[？?]", line):
            continue
        if term in line:
            candidates.append((span,))
        elif re.search(verb + r"(?:此|这)(?:一)?(?:招|术|法|门|种|项)", line):
            for anchor, statement in quotes.items():
                if term not in statement or not nearby(text, anchor, span):
                    continue
                gap = text[anchor[1] : span[0]]
                if re.search(r"[？?]|另(?:一|外)|换成|而非", gap):
                    continue
                if re.search(
                    re.escape(term) + r"[？?]|(?:何为|什么是)" + re.escape(term), statement
                ):
                    candidates.append((anchor, span))
    return list(candidates[0]) if len(candidates) == 1 else []


def narrative_answer(term, question, quotes, text):
    for resolver in (action_cost, reported_event, adjacent_name):
        result = resolver(term, question, quotes, text)
        if result is not None:
            return result
    return None


def linked_answer(term, question, quotes, text):
    """None defers to ordinary evidence checks. [] means a required link is missing."""
    for resolver in (bid_answer, measurement_answer, narrative_answer):
        result = resolver(term, question, quotes, text)
        if result is not None:
            return result
    return None


def prioritize_group(term, question, text, spans):
    """Keep a linked pair together when reserving slots for later searches."""
    quotes = {span: text[slice(*span)] for span in spans}
    linked = linked_answer(term, question, quotes, text)
    if linked and len(linked) > 1:
        return sorted(spans, key=lambda span: span not in linked)
    return spans
