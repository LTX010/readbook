"""Check the provenance of a location claim after lookups, never choose an action."""

import re

from ..contracts import ToolAction, VerificationIssue
from ..memory.events import request as event_request
from .checks import direct


def explicit_position(question, anchor):
    """Retain the standalone literal request check even if a plan mislabels it."""
    tail = direct.clean(question)
    if not anchor:
        # An explicitly empty model anchor may not make an ordinary text hit
        # sufficient for a named, standalone location request.
        match = re.fullmatch(rf"[\w·《》]{{1,24}}?({direct.POSITION_WORD}{direct.MENTION})", tail)
        if not match:
            return None
        return "previous" if direct.PREVIOUS_MENTION.fullmatch(match[1]) else "first"
    # The subject may precede or follow the position phrase. Match only the
    # literal anchor so a second question or a different subject stays intact.
    subject = rf'[“「"]?{re.escape(anchor)}[”」"]?'
    q = direct.clean(question)
    tail = re.sub(rf"^{subject}", "", q, count=1).strip()
    position = direct.POSITION_START.match(tail)
    if not position:
        return None
    suffix = tail[position.end() :].strip()
    if tail == q:
        suffix = re.sub(rf"^[了的]?{subject}", "", suffix, count=1).strip()
    if not re.fullmatch(r"[了的]?(?:是?在哪[里儿]?|在何处)?呢?", suffix):
        return None
    return "previous" if direct.PREVIOUS_MENTION.fullmatch(position[0]) else "first"


def requirements(session, plan):
    """Keep the reader's literal request independent of model-proposed constraints."""
    root = "anchor" if session.tools.term else "source"
    literal = explicit_position(session.question, session.tools.term)
    if literal:
        yield VerificationIssue("position_mismatch", 1, literal, root, "question")
    if plan.intent in {"first", "previous"} and not any(
        p.tool == plan.intent for p in plan.positions
    ):
        yield VerificationIssue("position_mismatch", 1, plan.intent, root, "intent")
    for p in plan.positions:
        yield VerificationIssue("position_mismatch", p.goal, p.tool, p.target, "position")


def preserves_positions(session, revised):
    """A revised plan cannot drop existing proof obligations for a stated occurrence."""
    # An ordinal alone may refer to the order of events.
    if not re.search(
        rf"(?:{direct.POSITION_WORD}|头一[回次]|最初|最开始)[^，。？！]*?(?:提及|提到|出现|出场|登场|亮相)",
        session.question,
    ):
        return True
    return set(requirements(session, session.plan)) <= set(requirements(session, revised))


def _certified(session, step, requirement):
    """Check the position lookup itself, even if it returned an existing quote ID."""
    source = step["source"]
    tool = requirement.tool
    if (
        step["tool"] != tool
        or bool(source) != (requirement.target == "source")
        or len(step["ids"]) != 1
        or (requirement.origin == "position" and step.get("goal") != requirement.goal)
    ):
        return False
    if (
        requirement.origin == "question"
        and not session.tools.term
        and explicit_position(session.question, step["term"]) != tool
    ):
        return False
    target = session.resolve(ToolAction(tool=tool, source=source, term=step["term"]))
    text, term = target.prefix.text, target.term
    pos = text.find(term) if tool == "first" else text.rfind(term, 0, target.sel.start)
    a, b = session.spans[step["ids"][0]]
    return a <= pos and pos + len(term) <= b


def new_position_proof(session):
    """A position lookup can add proof without adding text. Never select it here."""
    *previous, step = session.observations
    if step["tool"] not in {"first", "previous"} or not step["ids"]:
        return False
    return any(
        step.get("goal") == req.goal
        and _certified(session, step, req)
        and not any(
            old["ids"] == step["ids"]
            and old["source"] == step["source"]
            and old["term"] == step["term"]
            and _certified(session, old, req)
            for old in previous
        )
        for req in requirements(session, session.plan)
    )


def _included(step, requirement, support, group):
    if requirement.origin == "question":
        return tuple(step["ids"]) == group.display_ids and (
            not step["source"] or step["source"] in group.required_ids
        )
    ids = support[requirement.goal - 1]
    eid = step["ids"][0]
    source = step["source"]
    # This position goal may include its link, but no substitute occurrence.
    return (
        eid in ids
        and eid in group.display_ids
        and not set(ids).intersection(group.display_ids) - {eid, source}
        and (not source or source in group.required_ids)
    )


def position_issue(session, support, group):
    """Return the first unmet condition for this option; never authorize other options."""
    positions = [s for s in session.observations if s["tool"] in {"first", "previous"}]
    for req in requirements(session, session.plan):
        if not any(
            _certified(session, step, req) and _included(step, req, support, group)
            for step in positions
        ):
            return req
    if positions:
        # A word's last mention cannot alone certify its latest transfer.
        event = event_request(session.question, session.tools.term)
        if (
            event
            and event.by_item
            and not any(
                session.evidence[eid].tools - {"first", "previous"} for eid in group.display_ids
            )
        ):
            return VerificationIssue("event_proof")
    return None
