"""Identify relation direction, partners and transferred items."""

import re

from ..evidence.checks.joins import normalize_item, transfer_item
from ..evidence.checks.labels import VERBS
from ..guardrails.budget import MAX_QUOTES
from ..memory.extract import literal_links
from .events import transfer_events

RELATION_VERB = re.compile(
    rf"(?P<HELP>{VERBS['HELP']}|帮了)|(?P<GIVE>{VERBS['GIVE']}|转交)|(?P<WITH>同行)"
)


def relation_filter(term, question):
    """Return the requested predicate and whether the selected term receives the action."""
    verb = RELATION_VERB.search(question)
    if not verb:
        return None, None
    if verb.lastgroup == "WITH":
        return "WITH", None
    before, after = question[: verb.start()], question[verb.end() :]
    if "被" in before:
        patient, _, actor = before.rpartition("被")
        incoming = (
            term in patient
            or "谁" in actor
            or (term not in actor and bool(re.search("他|她|它|此人|对方", patient)))
        )
    elif term in before or term in after:
        # In “谁是陆桥帮助过的人”, the named subject outranks the opening 谁.
        incoming = term in after
    else:
        incoming = "谁" in before.removeprefix("谁是") or bool(
            re.match("(?:了|过)?(?:他|她|它|此人|对方)", after)
        )
    return verb.lastgroup, incoming


TRANSFER = re.compile(rf"[把将]([\w·]{{1,12}}?)(?:{VERBS['GIVE']})")


def transferred(text):
    match = TRANSFER.search(text)
    if not match:
        return None
    return normalize_item(match[1])


def matches_transfer(question, text, subject, recipient):
    requested = transferred(question)
    if not requested or requested in {"它", "他", "她"}:
        return True
    actual = transfer_item(text, subject, recipient)
    if not actual or not actual.endswith(requested):
        return False
    # A question may omit a possessor or color. Keep the original item for
    # comparing handoffs, so e.g. a red ticket cannot become a blue one.
    modifier = actual.removesuffix(requested)
    return (
        not modifier
        or modifier.endswith("的")
        or bool(re.fullmatch("[红橙黄绿青蓝紫白黑灰粉棕褐金银]色?", modifier))
    )


def partners(step):
    """Yield only endpoints actually observed on matching relation edges."""
    for link in step["links"]:
        if link["predicate"] == "SELF_ID":
            continue
        outgoing = link["subject"] == step["term"]
        yield link["object" if outgoing else "subject"], link["id"]


def lookup_relations(tools, *, prioritize=True, predicate=None, incoming=None, question=""):
    tools.calls.append("relations")
    spans = tools.search("")
    if question and predicate:
        # Middle chapters may be outside the first/last mention window.
        spans = sorted(set(spans + tools.search(question)))
    positions = [a for a, b in spans] + [tools.sel.start] if prioritize else []
    found = tools.get_links(
        tools.prefix.scope, tools.term, positions, predicate=predicate, incoming=incoming
    )
    literal = [
        edge
        for edge in literal_links(tools.prefix.text, spans, tools.term)
        if (predicate is None or edge[1] == predicate)
        and (incoming is None or (edge[2] == tools.term) == incoming)
    ]
    links = sorted(set(found + literal), key=lambda v: (-v[4], v[0], v[1], v[2]))
    if predicate == "GIVE":
        links = [
            link
            for link in links
            if matches_transfer(question, tools.prefix.text[link[3] : link[4]], link[0], link[2])
        ]
        item = transferred(question)
        if not links and item and item not in {"它", "他", "她"}:
            # A common speaker or a repeated question may have filled the
            # ranked window. Probe actual co-occurrences, newest first.
            for edge in transfer_events(tools.prefix, tools.term, item, incoming):
                sub, _, obj, a, b = edge
                if matches_transfer(question, tools.prefix.text[a:b], sub, obj):
                    links.append(edge)
                    if len(links) == MAX_QUOTES:
                        break
    return [
        {"subject": s, "predicate": p, "object": o, "start": a, "end": b}
        for s, p, o, a, b in links[:MAX_QUOTES]
        if 0 <= a < b <= tools.prefix.scope.cursor
    ]
