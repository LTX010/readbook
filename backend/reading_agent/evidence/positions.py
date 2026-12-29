"""Check the provenance of a location claim after lookups, never choose an action."""

import re

from ..contracts import ToolAction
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


def _certified(session, step, ids, group, tool, sourced):
    """Bind the selected ID to the exact position at this step's authorized anchor."""
    source = step["source"]
    if step["tool"] != tool or bool(source) != sourced or len(step["ids"]) != 1:
        return False
    eid = step["ids"][0]
    if eid not in ids or eid not in group.display_ids:
        return False
    # This position goal may include its link, but no substitute occurrence.
    if set(ids).intersection(group.display_ids) - {eid, source}:
        return False
    if source and source not in group.required_ids:
        return False
    target = session.resolve(ToolAction(tool=tool, source=source, term=step["term"]))
    text, term = target.prefix.text, target.term
    pos = text.find(term) if tool == "first" else text.rfind(term, 0, target.sel.start)
    a, b = session.spans[eid]
    return a <= pos and pos + len(term) <= b


def positions_match(session, support, group):
    """Verify each declared position independently of other goals in the same proof."""
    plan = session.plan
    steps = session.observations
    positions = [step for step in steps if step["tool"] in {"first", "previous"}]
    literal = explicit_position(session.question, session.tools.term)
    if literal and not any(
        tuple(step["ids"]) == group.display_ids
        and (session.tools.term or explicit_position(session.question, step["term"]) == literal)
        and _certified(session, step, group.display_ids, group, literal, not session.tools.term)
        for step in positions
    ):
        return False
    if (
        plan.intent in {"first", "previous"}
        and not any(p.tool == plan.intent for p in plan.positions)
        and not any(
            _certified(session, step, support[0], group, plan.intent, not session.tools.term)
            for step in positions
        )
    ):
        return False
    for p in plan.positions:
        if not any(
            step.get("goal") == p.goal
            and _certified(session, step, support[p.goal - 1], group, p.tool, p.target == "source")
            for step in positions
        ):
            return False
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
            return False
    return True
