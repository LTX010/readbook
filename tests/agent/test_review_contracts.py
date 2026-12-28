"""Review contracts use only the current attempt's scoped candidates."""

import pytest

from backend.reading_agent.contracts import EvidenceGroup, Origin, Rejected, Span, ToolAction
from backend.reading_agent.evidence.citations import citations
from backend.reading_agent.evidence.coverage import review_candidates
from backend.reading_agent.evidence.pool import EvidencePool
from backend.reading_agent.guardrails.budget import (
    MAX_CHARS,
    MAX_QUOTES,
    MAX_STEPS,
    REQUEST_SECONDS,
)
from backend.reading_agent.runtime.reflection import review_selection
from backend.reading_agent.runtime.state import Session
from backend.reading_agent.tools.search import ReadingTools
from backend.text import Problem, Snapshot, TextIndex


def register(pool, *spans, source="", edges=()):
    return pool.register_evidence(
        spans,
        cursor=pool.scope.cursor,
        count=MAX_QUOTES,
        budget=MAX_CHARS,
        edges=edges,
        action=ToolAction(tool="search", source=source),
    )


def session_for(text):
    scope = Snapshot("story", 7, len(text))
    tools = ReadingTools(TextIndex(text, [0]).prefix(scope), Span(0, 2), None)
    session = Session(tools, "这个人做了什么？")
    return session


def test_same_quote_can_have_independent_and_derived_origins():
    pool = EvidencePool(Snapshot("book", 1, 39), "rules")
    assert register(pool, (0, 6), (17, 28)) == {(0, 6): "E1", (17, 28): "E2"}
    assert register(pool, (0, 6), (17, 28), source="E2") == {(0, 6): "E1", (17, 28): "E2"}
    assert pool.chars == 17
    assert pool.evidence["E2"].sources == set()
    assert pool.evidence["E1"].max_input_end == 28
    assert len(pool.visible_origins("E1", 28)) == 2
    assert pool.visible_origins("E1", 6) == (Origin("search", (), 6),)
    assert not pool.visible_origins("E2", 6)
    assert register(pool, (8, 13), source="E1") == {(8, 13): "E3"}
    assert pool.visible_origins("E3", 13) == (Origin("search", ("E1",), 13),)
    assert pool.evidence["E3"].max_input_end == 28
    assert not pool.within_scope([(0, 6)], 6)  # scope mismatch, a fresh attempt is required
    later = EvidencePool(Snapshot("book", 2, 6), "rules")
    assert register(later, (0, 6)) == {(0, 6): "E1"}
    assert later.evidence["E1"].sources == set()


@pytest.mark.parametrize(
    "extra",
    [
        {"book_id": "other"},
        {"revision": 5},
        {"processing_version": "new"},
        {"max_input_end": 11},
        {"max_input_end": 4},
    ],
)
def test_foreign_stale_or_hidden_sources_rejected_before_registration(extra):
    pool = EvidencePool(Snapshot("book", 1, 10), "rules")
    edge = {"start": 0, "end": 5, "max_input_end": 6, **extra}
    with pytest.raises(Rejected):
        register(pool, (0, 5), edges=[edge])
    assert not pool.spans


def test_cycles_and_dangling_sources_cannot_justify_a_span():
    pool = EvidencePool(Snapshot("book", 1, 12))
    with pytest.raises(Rejected):
        register(pool, (0, 3), source="E1")
    register(pool, (0, 3))
    register(pool, (4, 8), source="E1")
    register(pool, (0, 3), source="E2")
    assert pool.evidence["E1"].sources == set()
    pool.evidence["E1"].origins = [Origin("search", ("E2", "E1"), 8)]
    assert not pool.within_scope([(0, 3)], 12)
    assert not pool.within_scope([(4, 8)], 12)


def test_distinct_input_bounds_on_the_same_span_keep_independent_routes():
    pool = EvidencePool(Snapshot("book", 1, 20))
    edges = [{"start": 0, "end": 4, "max_input_end": bound} for bound in (18, 6, 6)]
    register(pool, (0, 4), edges=edges)
    register(pool, (6, 9), source="E1")
    assert pool.evidence["E2"].max_input_end == 18
    assert pool.visible_origins("E2", 9) == (Origin("search", ("E1",), 9),)
    assert len(pool.visible_origins("E2", 18)) == 2
    assert pool.chars == 7


def test_descendant_bound_cannot_hide_a_broken_intermediate_route():
    pool = EvidencePool(Snapshot("book", 1, 20))
    register(pool, (10, 14))
    register(pool, (0, 4), source="E1")
    register(pool, (15, 19), source="E2")
    assert pool.visible_origins("E3", 20)
    pool.evidence["E2"].origins = [Origin("search", ("E1",), 4)]
    assert not pool.visible_origins("E2", 20)
    assert not pool.visible_origins("E3", 20)
    with pytest.raises(Rejected):
        register(pool, (6, 8), source="E3")


def test_shared_member_does_not_complete_or_uniquely_identify_a_group():
    groups = {"G1": EvidenceGroup(("E1", "E2")), "G2": EvidenceGroup(("E1", "E3"))}
    assert review_selection({"E1"}, groups).code == "unverified"
    assert review_selection({"E1", "E2"}, groups).code == "complete"
    assert review_selection({"E1", "E4"}, groups).code == "unverified"
    assert review_selection({"E3"}, groups).missing_ids == ("E1",)
    for invalid in [
        (("E1",), ("E1",), ("E1",)),
        (("E1",), (), ("E2",)),
        (("E1", "E1"), (), ("E1",)),
    ]:
        with pytest.raises(Rejected):
            EvidenceGroup(*invalid)


def test_shared_step_quote_character_and_display_limits():
    session = session_for("向晨在甲板上等人。")
    for tool in ("first", "previous", "search", "relations"):
        session.execute(ToolAction(tool=tool))
    assert len(session.observations) == MAX_STEPS == 4
    assert session.remaining == 0
    with pytest.raises(Rejected, match="budget"):
        session.execute(ToolAction(tool="search"))
    text = "铜铃" * 1200
    session = session_for(text)
    register(session, (0, 2200), (2200, 2201))
    assert session.chars == MAX_CHARS == 2200 and session.remaining == 0
    session = session_for(text)
    register(session, *[(n, n + 1) for n in range(9)])
    assert len(session.spans) == MAX_QUOTES == 8 and session.remaining == 0
    assert len(citations(session.tools.prefix, list(session.spans.values())[:3])) == 3
    with pytest.raises(Problem):
        citations(session.tools.prefix, list(session.spans.values())[:4])


def test_scope_guard_and_exact_deadline(monkeypatch):
    session = session_for("许林走进院子。")
    session.deadline = session.started + REQUEST_SECONDS
    monkeypatch.setattr(
        "backend.reading_agent.runtime.state.monotonic", lambda: session.started + 11.999
    )
    session.checkpoint()
    monkeypatch.setattr(
        "backend.reading_agent.runtime.state.monotonic", lambda: session.started + 12
    )
    with pytest.raises(TimeoutError):
        session.checkpoint()


def test_conflicting_event_is_not_a_search_miss(monkeypatch):
    class Conflicting(list):
        outcome = "conflict"

    session = session_for("许林走进院子。")
    monkeypatch.setattr(
        "backend.reading_agent.runtime.state.lookup", lambda *a, **k: ([], Conflicting())
    )
    step = session.execute(ToolAction(tool="relations"))
    assert step["outcome"] == "conflict" and not step["ids"]
    assert review_candidates(session).code == "conflict"
