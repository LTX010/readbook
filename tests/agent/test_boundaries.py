"""The agent components can be tested without a database or model service."""

import pytest
from pydantic import ValidationError

from backend.portrait import PortraitSource
from backend.reading_agent.contracts import EvidenceGroup, Rejected, ReviewResult, Span, ToolAction
from backend.reading_agent.evidence.pool import EvidencePool
from backend.reading_agent.guardrails.actions import resolve
from backend.reading_agent.guardrails.scope import ScopeGuard
from backend.reading_agent.memory.resolve import alias_evidence
from backend.reading_agent.runtime.reflection import review_selection
from backend.reading_agent.telemetry import public_steps
from backend.reading_agent.tools.search import ReadingTools
from backend.text import Problem, Snapshot, TextIndex


@pytest.mark.parametrize("tool", ["portrait", "extract", "progress", "events", "migrate"])
def test_non_planner_capabilities_are_not_actions(tool):
    with pytest.raises(ValidationError):
        ToolAction(tool=tool)


def test_followup_requires_a_term_in_the_referenced_span():
    text = "江岚叫来周柠。周柠手里有车票。"
    prefix = TextIndex(text, [0]).prefix(Snapshot("station", 1, len(text)))
    tools = ReadingTools(prefix, Span(0, 2), None)
    pool = EvidencePool()
    ids = pool.register_evidence([(0, 7), (0, 7)], cursor=len(text), count=1, budget=7)
    assert ids == {(0, 7): "E1"} and pool.chars == 7
    action = ToolAction(tool="first", source="e1", term="周柠")
    assert resolve(tools, pool.spans, action).sel == Span(4, 6)
    with pytest.raises(Rejected):
        resolve(tools, pool.spans, ToolAction(tool="first", source="E1", term="车票"))
    with pytest.raises(Rejected):
        pool.select(["E1", "E1"])


def test_review_does_not_repair_missing_model_choices():
    groups = {"G1": EvidenceGroup(("E2", "E1"))}
    assert review_selection(set(), groups) == ReviewResult("abstain")
    assert review_selection({"E1"}, groups) == ReviewResult(
        "incomplete_selection", ("E2",), allowed_actions=("reselect",)
    )
    assert review_selection({"E1", "E2"}, groups) == ReviewResult("complete")


def test_alias_resolution_requires_a_unique_definition():
    quotes = {(0, 9): "周柠的笔名是秋水。"}
    assert alias_evidence("秋水", "秋水是谁的笔名？", quotes) == [(0, 9)]
    quotes[9, 18] = "江岚的笔名是秋水。"
    assert alias_evidence("秋水", "秋水是谁的笔名？", quotes) == []


def test_trace_excludes_terms_and_relationships():
    step = {"tool": "relations", "source": "E1", "ids": ["E2"]}
    private = {**step, "term": "周柠", "links": [{"subject": "周柠", "object": "江岚"}]}
    assert public_steps([private]) == [step]


def test_portrait_excerpts_obey_scope_and_max_input_end():
    text = TextIndex("周柠穿蓝衣。江岚穿白衣。", [0])
    scope = Snapshot("station", 1, 6)
    source = PortraitSource(scope, (0, 2), ((2, 5),), 6)
    assert source.excerpts(text.prefix(scope)) == ("穿蓝衣",)
    with pytest.raises(Problem) as exc:
        source.excerpts(text.prefix(Snapshot("station", 2, 6)))
    assert exc.value.code == "SCOPE_CHANGED"
    for end, limit in [(5, 4), (7, 7)]:
        with pytest.raises(Problem):
            PortraitSource(scope, (0, 2), ((2, end),), limit).excerpts(text.prefix(scope))


@pytest.mark.parametrize("changed", [{"id": "other"}, {"revision": 2}, {"cursor": 9}])
def test_guard_revalidates_book_revision_and_cursor(changed):
    state = {"id": "book", "revision": 1, "cursor": 10}
    guard = ScopeGuard(Snapshot("book", 1, 10), lambda key, revision: state)
    guard.recheck()
    state.update(changed)
    with pytest.raises(Problem) as exc:
        guard.recheck()
    assert exc.value.code == "SCOPE_CHANGED"
