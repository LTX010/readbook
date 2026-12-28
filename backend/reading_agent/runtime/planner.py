"""Translate a scoped request and accumulated evidence into the next tool action."""

import re

from ..contracts import Rejected, Span, ToolAction
from ..evidence.checks import direct, grounding, handoff, numbered, roles
from ..evidence.checks.joins import secondary_clue
from ..evidence.checks.references import certain
from ..evidence.checks.relations import relation_filter
from ..evidence.checks.role_chain import review_occupations
from ..evidence.checks.support import question_parts
from ..guardrails.scope import ScopeGuard
from ..language import DENY
from ..llm.provider import AutonomousModel
from ..llm.schemas import TaskPlan
from ..memory.events import request as event_request
from ..memory.extract import literal_links
from ..memory.proof import enabled as memory_enabled
from ..observations import observer
from ..tasks.question import FIRST, PREVIOUS, question_subject
from ..tools.registry import READ_TOOLS


def literal_subject(question, prefix):
    """Locate a root query term without looking beyond the confirmed prefix."""
    event = event_request(question)
    candidate = (
        event.term if event and event.by_item else question_subject(question, text=prefix.text)
    )
    if (title := re.match(r"《[^《》\s]{1,22}》", question)) and title[0] in prefix.text:
        return title[0]
    if not candidate:
        return ""
    # The subject matcher may include a verb phrase before a possessive.
    # Strip it only if a subject and action are actually separated in the question.
    for part in (candidate, re.split("赠|递|送|借|交|救|转|托|捐|寄|用|以|拿", candidate, 1)[0]):
        if len(part) >= 2 and part in prefix.text:
            return part
    return ""


def previous_lookup(question, anchor):
    """Narrow the plan only for a standalone occurrence lookup."""
    return bool(
        anchor and direct.PREVIOUS_MENTION.fullmatch(direct.clean(question).removeprefix(anchor))
    )


def minimum_goals(session):
    """Count dependencies in the question only, without inspecting the lookup results."""
    if (
        session.requires_third
        or review_occupations(session.question, {}) is not None
        or grounding.referred_object(session.cleaned_question, {}) is not None
    ):
        return 3
    _, role = session.role
    if role:
        return len(role.roles) + int(role.verb != "identity")
    if (
        session.handoff
        or handoff.passive_request(session.question)
        or numbered.reference(session.question)
        or (
            direct.ROLE_HEAD.match(session.cleaned_question)
            and len(question_parts(session.question)) > 1
        )
    ):
        return 2
    return 1


async def understand(session, model: AutonomousModel, guard: ScopeGuard):
    """A model may propose an anchor, but only the prefix can grant it."""
    tools = session.tools
    anchor = tools.term or literal_subject(session.question, tools.prefix)
    if not anchor and session.handoff:
        subject = session.handoff.subject(tools.prefix.text)
        if subject and subject in tools.prefix.text:
            anchor = subject
    offered = tuple(t for t in READ_TOOLS if t != "memory" or memory_enabled())
    if previous_lookup(session.question, anchor):
        offered = ("previous", "search")
    tools.calls.append("understand")
    if trace := observer.get():
        trace.call("understand")
    payload = {
        "question": session.question,
        "anchor": anchor,
        "tools": offered,
        "remaining": session.remaining,
    }
    # Leave the facts, tool choices and early stopping decision to the model.
    if (count := minimum_goals(session)) > 1:
        payload["minimum_goals"] = count
    raw = await model.understand(payload)
    session.checkpoint(guard)
    plan = TaskPlan.model_validate(raw)
    if trace:
        trace.validated(plan.intent)
    if tools.sel is None and (plan.anchor or anchor):
        proposed = plan.anchor or anchor
        if proposed not in session.question or any(c.isspace() for c in proposed):
            raise Rejected("invalid_action")
        start = tools.prefix.text.rfind(proposed)
        # An overlong phrase copied from the question need not occur verbatim
        # in the book. Keep the already grounded subject available in that case.
        if start < 0 and anchor and anchor in proposed:
            proposed = anchor
            start = tools.prefix.text.rfind(proposed)
        if start >= 0:
            session.tools = tools.focus(Span(start, start + len(proposed)))
    session.plan = plan


def task_payload(session):
    return {**session.payload(), "goals": list(session.plan.goals), "intent": session.plan.intent}


def followup_terms(session):
    """Offer literal endpoints even for tools that returned passages without edges."""
    step = session.observations[-1]
    who = step["term"]
    parts = question_parts(session.question)
    if not who or not parts or step["tool"] not in {"search", "person", "relations"}:
        return {}
    seen = {s["term"] for s in session.observations}
    # A later question may reverse the direction of the first relation.
    clause = parts[min(len(session.observations), len(parts)) - 1]
    _, incoming = relation_filter(who, clause)
    _, request = session.role
    options, preferred = {}, {}
    for eid in step["ids"]:
        line = session.quote(eid)
        pairs = [(a, b) for a, _, b, _, _ in literal_links(line, [(0, len(line))], who)]
        if certain(line) and not DENY.search(line):
            pairs.extend((a, b) for _, a, _, _, b in handoff.transfers(line))
        pairs.extend((e["subject"], e["object"]) for e in step.get("links", ()) if e["id"] == eid)
        if request:
            for role in request.roles:
                pairs.extend((who, name) for name in roles.bindings(who, role, line))
        for actor, recipient in pairs:
            if who not in (actor, recipient):
                continue
            term = recipient if who == actor else actor
            if (
                term in seen
                or term not in line
                or not 1 <= len(term) <= 24
                or any(c.isspace() for c in term)
            ):
                continue
            options.setdefault(eid, set()).add(term)
            if incoming is not None and (who == recipient) == incoming:
                preferred.setdefault(eid, set()).add(term)
    return {eid: sorted(terms) for eid, terms in (preferred or options).items()}


def sourced_terms(session):
    """Keep the source even when the first lookup had no person as its anchor."""
    step = session.observations[-1]
    if not step["ids"] or step["tool"] not in {"search", "person", "relations"}:
        return {}
    seen = {s["term"] for s in session.observations}
    terms = {}

    if task := session.handoff or handoff.passive_request(session.question):
        for eid, recipient, _, _ in handoff.origins(session, task):
            if eid in step["ids"] and recipient not in seen:
                terms.setdefault(eid, set()).add(recipient)
    elif session.requires_third and step["source"]:
        for eid in step["ids"]:
            word = secondary_clue(session.followup[2], step["term"], session.quote(eid))
            if word and word not in seen and len(word) <= 24:
                terms.setdefault(eid, set()).add(word)
    elif not step["source"] and (role := direct.ROLE_HEAD.match(session.cleaned_question)):
        for eid in step["ids"]:
            for name in roles.bindings(step["term"], role[2], session.quote(eid)):
                if name not in seen:
                    terms.setdefault(eid, set()).add(name)
    elif step["source"] and grounding.referred_object(session.cleaned_question, {}) is not None:
        # A follow-up can explicitly name the object found in the preceding passage.
        tail = question_parts(session.question)[-1]
        for eid in step["ids"]:
            line = session.quote(eid)
            if step["term"] not in line or not certain(line) or DENY.search(line):
                continue
            for size in range(min(24, len(tail)), 1, -1):
                if tail[:size] in line and tail[:size] not in seen:
                    terms.setdefault(eid, set()).add(tail[:size])
                    break
    return {eid: sorted(words) for eid, words in terms.items()} or followup_terms(session)


async def plan_step(session, model: AutonomousModel, guard: ScopeGuard, goal: int, *, source=None):
    """Ask for exactly one action. Goals never authorize arbitrary terms."""
    session.tools.calls.append("replan" if source is not None else "plan")
    current = session.plan.goals[goal - 1]
    tools = READ_TOOLS if session.tools.term or session.spans else ("search",)
    if not memory_enabled():
        tools = tuple(t for t in tools if t != "memory")
    if session.tools.term or session.spans:
        # A relationship edge does not describe a person's profession.
        if session.spans and re.search(
            "职务|职位|职业|职称|担任|任职|工作岗位|地点|藏在|藏哪|去向|位置|哪里|何处", current
        ):
            tools = ("search", "person")
        # A follow-up about an earlier appearance refers to the newly
        # observed name, even when the question omits an ordinal.
        prior = session.spans and re.search("之前.{0,8}(?:出现|提到|提及)", session.question)
        if prior or FIRST.search(session.question):
            tools = (*tools, "first")
        if prior or PREVIOUS.search(session.question):
            tools = (*tools, "previous")
    # An edge from the owner says nothing about an action performed by their
    # teacher or relative. Locate the actual actor before following an edge.
    owner, role = session.role
    if not session.observations and session.tools.term:
        if role and owner == session.tools.term:
            tools = ("search", "person")
        elif previous_lookup(session.question, session.tools.term):
            tools = ("previous", "search")
    payload = {
        **task_payload(session),
        "goal": goal,
        "current_goal": current,
        "tools": tools,
        "replan_source": source,
    }
    query = event_request(session.question, session.tools.term)
    if "memory" in tools and query and query.term == session.tools.term:
        # Describe tool scope from the question alone. This is not a probe and
        # must be identical whether or not the index knows an alias or action.
        payload["memory_capability"] = (
            "优先用 memory 按物品查交接和顺序，未覆盖再查原文"
            if query.by_item
            else "优先用 memory 核对动作、同行与别名出处，未覆盖再查原文"
        )
    if numbered.reference(session.question):
        # These questions require an exact identifier from a returned passage.
        # Relation and actor indices cannot supply a subsequent object's use.
        clues = numbered.identifiers(session.question, payload["evidence"])
        tools = ("search", "person") if session.tools.term else ("search",)
        payload.update(tools=tools, reference_terms=clues)
    elif (
        source is None
        and session.observations
        and len(session.plan.goals) > 1
        and (terms := sourced_terms(session))
    ):
        payload["followup_terms"] = terms
    if trace := observer.get():
        trace.call("replan" if source is not None else "act")
    raw = await model.act(payload)
    session.checkpoint(guard)
    action = ToolAction.model_validate(raw)
    if trace:
        trace.validated(action.tool)
    if action.tool == "finish":
        if action.source or action.term:
            raise Rejected("invalid_action")
        return None
    if action.tool not in tools:
        raise Rejected("invalid_action")
    if source is not None and action.source != source:
        raise Rejected("invalid_action")
    return action
