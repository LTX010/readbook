"""Check selected spans, including attribution and multi-step paths."""

import re

from ..language import ACTION, DENY, SPEECH_MARKERS, VERBS, label
from ..memory.extract import literal_links
from .checks import handoff
from .checks.joins import secondary_clue, supports_action, transfer_item
from .checks.relations import matches_transfer, partners, relation_filter, transferred
from .checks.support import covers_questions, needs_explanation, select_evidence, statements


def matches_relation(term, question, sub, pred, obj, quote):
    predicate, incoming = relation_filter(term, question)
    return (
        term in (sub, obj)
        and (not predicate or pred == predicate)
        and (incoming is None or (sub != term) == incoming)
        and (pred != "GIVE" or matches_transfer(question, quote, sub, obj))
    )


def relation_evidence(session, spans):
    """A model may select a search quote instead of using the relations tool."""
    question = session.question
    term = session.tools.term
    text = session.tools.prefix.text
    links = [
        (edge["subject"], edge["predicate"], edge["object"], session.spans[edge["id"]])
        for step in session.observations
        if step["term"] == term
        for edge in step.get("links", [])
    ]
    links.extend(
        (sub, pred, obj, (a, b)) for sub, pred, obj, a, b in literal_links(text, spans, term)
    )
    valid = {
        span
        for sub, pred, obj, span in links
        if matches_relation(term, question, sub, pred, obj, text[slice(*span)])
    }
    return [span for span in spans if span in valid]


def _third_span(session, allowed, right, person, eid):
    clue = secondary_clue(right, person, session.quote(eid))
    if not clue:
        return None
    for step in session.observations:
        if (step["source"], step["term"], step["tool"]) != (eid, clue, "search"):
            continue
        for rid in step["ids"]:
            span = session.spans[rid]
            if (
                span in allowed
                and span[0] > session.spans[eid][0]
                and supports_action(right, clue, session.quote(rid))
            ):
                return span
    return None


def verified_partners(session, step, question):
    """A model can choose any reader tool. Verify the relation against its source."""
    if session.plan is None:
        if step["tool"] == "relations":
            yield from partners(step)
        return
    term = step["term"]
    links = step.get("links", [])
    if "links" not in step:
        by_span = {session.spans[eid]: eid for eid in step["ids"]}
        links = [
            {"subject": sub, "predicate": pred, "object": obj, "id": by_span[a, b]}
            for sub, pred, obj, a, b in literal_links(session.tools.prefix.text, by_span, term)
        ]
    checked = [
        edge
        for edge in links
        if matches_relation(
            term,
            question,
            edge["subject"],
            edge["predicate"],
            edge["object"],
            session.quote(edge["id"]),
        )
    ]
    yield from partners({"term": term, "links": checked})


def chain_evidence(session, spans):
    """Accept only selected paths whose follow-ups cite the preceding evidence ID."""
    if session.handoff:
        return handoff.evidence(session, session.handoff, spans)
    left, tool, right = session.followup
    sequential = re.search("又|接着|然后|后来|之后|转交", session.question)
    allowed = set(spans)
    roots = {
        (partner, source)
        for step in session.observations
        if not step["source"]
        for partner, source in verified_partners(session, step, left)
        if session.spans[source] in allowed
    }
    for step in session.observations:
        person, source = step["term"], step["source"]
        if (person, source) not in roots:
            continue
        start = session.spans[source]
        if tool == "relations":
            targets = [
                (other, eid)
                for other, eid in verified_partners(session, step, right)
                if other != session.tools.term
            ]
        elif step["tool"] != tool:
            continue
        else:
            targets = [(None, eid) for eid in step["ids"]]
        for other, eid in targets:
            end = session.spans[eid]
            if end not in allowed or (sequential and end[0] <= start[0]):
                continue
            if (
                tool == "relations"
                and relation_filter(session.tools.term, left) == ("GIVE", False)
                and relation_filter(person, right) == ("GIVE", False)
            ):
                item = transfer_item(session.quote(source), session.tools.term, person)
                if (
                    end <= start
                    or not item
                    or transfer_item(session.quote(eid), person, other) != item
                ):
                    continue
            if tool == "search":
                if session.requires_third:
                    last = _third_span(session, allowed, right, person, eid)
                    if last and start != end and start != last:
                        return [start, end, last]
                    continue
                if not any(person + cue in session.quote(eid) for cue in SPEECH_MARKERS):
                    continue
            return list(dict.fromkeys([start, end]))
    return []


def unbound_evidence(session, spans):
    """Object-led questions lack a named actor. Check the original search and roles."""
    roots = {
        session.spans[eid]
        for step in session.observations
        if not step["source"] and step["tool"] == "search"
        for eid in step["ids"]
    }
    spans = [span for span in spans if span in roots]
    question = session.question
    text = session.tools.prefix.text
    verb = re.search(VERBS["GIVE"], question)
    if not verb:
        action = ACTION.search(question)
        if not action:
            return spans
        return [
            span
            for span in spans
            if any(
                action[0] in line and not DENY.search(line) and label(line) == "QUOTE"
                for line in statements(text[slice(*span)])
            )
        ]
    before = question[: verb.start()].removesuffix("当时")
    after = question[verb.end() :].removeprefix("了").strip("？?呢啊")
    # “纸舟交给谁” omits 把. “谁把纸舟交给林安” names the recipient.
    if not transferred(question) and before not in {"", "谁"}:
        question = "把" + before + question[verb.start() :]
    valid = {
        (a, b)
        for sub, pred, obj, a, b in literal_links(text, spans)
        if pred == "GIVE"
        and after in {"", "谁", "哪位", obj}
        and matches_transfer(question, text[a:b], sub, obj)
    }
    return [span for span in spans if span in valid]


def verify_selection(session, spans, *, engine, intent, direct):
    tools = session.tools
    question = session.question
    # A model can plan past a legacy routing miss. Without a complete reviewed
    # group, one selected fact cannot certify an unsupported compound request.
    if session.v2 and intent == "abstain":
        return []
    if spans and tools.sel is None:
        spans = unbound_evidence(session, spans)
    if spans and (
        intent == "search" or (intent in {"first", "previous"} and needs_explanation(question))
    ):
        spans = select_evidence(session, spans, model=engine == "model", direct=direct)
    if spans and engine == "model":
        if intent == "chain":
            spans = chain_evidence(session, spans)
        elif intent == "relations":
            spans = relation_evidence(session, spans)
    if (
        session.v2
        and spans
        and not covers_questions(session, (tools.prefix.text[a:b] for a, b in spans))
    ):
        return []
    return spans
