"""End-to-end architecture checks with deterministic model decisions."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span, ToolAction
from backend.reading_agent.runtime.state import Session
from backend.storage import Store
from backend.text import Problem
from scripts.eval_agent import load_story

FIRST = "徐秋把书交给方晓。"
NEXT = "方晓把书交给姚冬。"
READ = FIRST + "\n" + NEXT
HIDDEN = "白鹤飞走了。"
QUESTION = "徐秋把书交给谁，对方又转交给谁？"


@pytest.fixture
def reader(tmp_path):
    store = Store(tmp_path, "scope")
    with closing(store.db):
        key = store.add("private.txt", (READ + HIDDEN).encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(READ), confirm=True))
        yield store, key


def evidence(*ids):
    return {"status": "EVIDENCE", "items": [{"id": eid, "kind": "QUOTE"} for eid in ids]}


class Script:
    ready = True

    def __init__(self, actions, support, decisions, goals=("交接",)):
        self.actions = iter(actions)
        self.support = iter(support)
        self.decisions = iter(decisions)
        self.goals = list(goals)
        self.stages = []
        self.inputs = []

    def record(self, name, data):
        self.stages.append(name)
        self.inputs.append(data)
        assert HIDDEN not in str(data) and "private.txt" not in str(data)
        assert "max_input_end" not in str(data)

    async def understand(self, data):
        self.record("understand", data)
        return {"intent": "chain", "goals": self.goals, "anchor": "徐秋"}

    async def act(self, data):
        self.record("replan" if data["replan_source"] is not None else "act", data)
        return next(self.actions)

    async def analyze(self, data):
        self.record("analyze", data)
        return {"support": next(self.support)}

    async def reflect(self, data):
        self.record("reflect", data)
        return next(self.decisions)


def ask(reader, model, question=QUESTION, selection=None):
    store, key = reader
    agent = ReadingAgent(store, model)
    assert agent.version == "v2"
    return asyncio.run(agent.run(key, 1, selection, question))


ROOT = {"tool": "relations"}
NEXT_PERSON = {"tool": "relations", "source": "E1", "term": "方晓"}
REPLAN = {"status": "REPLAN", "missing_goal": 1, "source": "E1"}


@pytest.mark.parametrize("selection", [None, Span(0, 2)])
def test_sourced_replan_then_verify_exact_citations(reader, selection):
    model = Script([ROOT, NEXT_PERSON], [[[]], [["E1", "E2"]]], [REPLAN, evidence("E1", "E2")])
    result = ask(reader, model, selection=selection)
    assert model.stages == [
        "understand",
        "act",
        "analyze",
        "reflect",
        "replan",
        "analyze",
        "reflect",
    ]
    assert model.inputs[4]["replan_source"] == "E1"
    assert not model.inputs[-1]["can_replan"]
    assert result["engine"] == "model" and result["fallback"] is None
    assert [x["text"] for x in result["items"]] == [FIRST, NEXT]
    assert result["steps"][1]["source"] == "E1"
    assert result["tools"][-1] == "verify"
    assert all(set(step) == {"tool", "ids", "source"} for step in result["steps"])


def test_model_chooses_each_subtask_and_must_cover_all_of_them(reader):
    for support, expected in [([["E1"], ["E2"]], "EVIDENCE"), ([["E1"], []], "INSUFFICIENT")]:
        model = Script([ROOT, NEXT_PERSON], [support], [evidence("E1", "E2")], ("交付", "转交"))
        result = ask(reader, model)
        assert result["status"] == expected and result["fallback"] is None
        assert model.stages == ["understand", "act", "act", "analyze", "reflect"]
        assert [data["goal"] for data in model.inputs if "goal" in data] == [1, 2]


@pytest.mark.parametrize("end", ["CONFLICT", "INSUFFICIENT"])
@pytest.mark.parametrize("extra", [{}, {"missing_goal": 1, "source": "E1"}, evidence("E1")])
def test_terminal_decision_never_retries_or_falls_back(reader, end, extra):
    model = Script([ROOT], [[["E1"]]], [{**extra, "status": end}])
    result = ask(reader, model)
    assert model.stages == ["understand", "act", "analyze", "reflect"]
    assert result["status"] == "INSUFFICIENT" and result["items"] == []
    assert result["engine"] == "model" and not result["fallback"]


def test_followup_budget_and_duplicate_stop(reader):
    model = Script([ROOT, NEXT_PERSON], [[[]], [[]]], [REPLAN, REPLAN])
    assert ask(reader, model)["items"] == []
    assert model.stages.count("replan") == 1
    duplicate = Script([ROOT, ROOT], [[[]]], [{"status": "REPLAN", "missing_goal": 1}])
    result = ask(reader, duplicate)
    assert len(result["steps"]) == 1 and not result["items"] and not result["fallback"]


def test_bad_reference_abandons_model_session(reader):
    model = Script([ROOT], [[[]]], [{**REPLAN, "source": "E9"}])
    result = ask(reader, model)
    assert result["engine"] == "rules" and result["fallback"] == "invalid_action"
    assert result["steps"][0]["ids"] == ["E1"]
    assert "replan" not in model.stages


@pytest.mark.parametrize("stage", ["understand", "act", "analyze", "reflect", "replan"])
def test_progress_change_aborts_each_stage_before_the_next_one(reader, stage):
    store, key = reader
    model = Script([ROOT, NEXT_PERSON], [[[]]], [REPLAN])
    record = model.record

    def change(name, data):
        record(name, data)
        if name == stage:
            store.progress(key, Change(revision=1, cursor=len(FIRST), confirm=True))

    model.record = change
    with pytest.raises(Problem) as error:
        ask(reader, model)
    assert error.value.code == "SCOPE_CHANGED" and model.stages[-1] == stage


def test_scope_blocks_before_understanding(reader):
    model = Script([], [], [])
    with pytest.raises(Problem):
        ask(reader, model, selection=Span(len(READ), len(READ) + 1))
    assert ask(reader, model, question="结局是什么？")["status"] == "INSUFFICIENT"
    assert not model.stages


def test_all_four_tools_are_read_only_and_memory_survives_restart(tmp_path):
    store = Store(tmp_path, "facts")
    with closing(store.db):
        key = store.add("example.txt", READ.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(READ), confirm=True))
        store.finish(store.claim(), [("徐秋", "GIVE", "方晓", 0, len(FIRST))])
    store = Store(tmp_path, "facts")
    with closing(store.db):
        store.db.execute("UPDATE jobs SET state='queued'")
        store.db.commit()
        agent = ReadingAgent(store)
        before = store.db.total_changes
        session = Session(agent.tools(key, 1, Span(0, 2)), QUESTION)
        for name in ("memory", "relations", "person", "search"):
            step = session.execute(ToolAction(tool=name))
            assert "E1" in step["ids"] and step["outcome"] == "hit"
        assert session.remaining == 0
        assert store.db.total_changes == before
        assert session.evidence["E1"].max_input_end == len(READ)
        assert session.evidence["E1"].tools == {"memory", "relations", "person", "search"}
        assert session.quote("E1") == FIRST
        second = Session(agent.tools(key, 1, Span(0, 2)), QUESTION)
        second.execute(ToolAction(tool="memory"))
        step = second.execute(ToolAction(tool="person", source="E1", term="方晓"))
        target = next(i for i in step["ids"] if second.quote(i) == NEXT)
        assert second.evidence[target].sources == {"E1"}
        assert second.evidence[target].max_input_end == len(READ)
        store.progress(key, Change(revision=1, cursor=len(FIRST), confirm=True))
        reduced = agent.tools(key, 2, Span(0, 2))
        assert reduced.memory() == []
        assert reduced.relations()[0]["object"] == "方晓"


def test_unfinished_memory_has_distinct_result_and_never_writes(reader):
    store, key = reader
    agent = ReadingAgent(store)
    tools = agent.tools(key, 1, Span(0, 2))
    changes = store.db.total_changes
    assert not store.facts.lookup_scoped(tools.prefix.scope, "徐秋")
    first = Session(tools, QUESTION)
    step = first.execute(ToolAction(tool="memory"))
    assert step["outcome"] == "not_ready" and not step["ids"]
    assert first.execute(ToolAction(tool="search"))["outcome"] == "hit"
    assert store.db.total_changes == changes
    store.finish(store.claim(), [])
    second = Session(tools, QUESTION)
    # A completed block can have no relationship rows and still contain a
    # verified transfer. A missing event requires a different visible term.
    assert second.execute(ToolAction(tool="memory"))["outcome"] == "hit"
    missing = Session(agent.tools(key, 1, Span(2, 4)), "这两个字在哪儿？")
    assert missing.execute(ToolAction(tool="memory"))["outcome"] == "miss"


def test_repeat_during_decomposition_stops_without_an_extra_model_call(reader):
    model = Script([ROOT, ROOT], [], [], ("第一问", "第二问"))
    result = ask(reader, model)
    assert result["status"] == "INSUFFICIENT" and not result["fallback"]
    assert model.stages == ["understand", "act", "act"]
    assert len(result["steps"]) == 1


def test_recheck_rejects_unregistered_or_late_input(reader):
    store, key = reader
    tools = ReadingAgent(store).tools(key, 1, Span(0, 2))
    session = Session(tools, QUESTION)
    session.execute(ToolAction(tool="relations"))
    assert session.within_scope([(0, len(FIRST))], len(READ))
    assert not session.within_scope([(0, 1)], len(READ))
    session.evidence["E1"].max_input_end = len(READ) + 1
    assert not session.within_scope([(0, len(FIRST))], len(READ))


@pytest.mark.parametrize("tool", ["search", "person", "relations", "memory"])
def test_chain_verification_is_independent_of_tool_choice(reader, tool):
    store, _ = reader
    store.finish(
        store.claim(),
        [
            ("徐秋", "GIVE", "方晓", 0, len(FIRST)),
            ("方晓", "GIVE", "姚冬", len(FIRST) + 1, len(READ)),
        ],
    )
    for item, expected in [("书", "EVIDENCE"), ("雨伞", "INSUFFICIENT")]:
        model = Script(
            [{"tool": tool}, {**NEXT_PERSON, "tool": tool}],
            [[["E1"], ["E2"]]],
            [evidence("E1", "E2")],
            ("交付", "转交"),
        )
        result = ask(reader, model, question=QUESTION.replace("书", item))
        assert not result["fallback"] and result["engine"] == "model"
        assert result["status"] == expected, result
        assert [step["tool"] for step in result["steps"]] == [tool, tool]


class SeedPlan:
    """Fixture for #43. Read only the evidence returned with this request."""

    ready = True

    def __init__(self):
        self.calls = []
        self.selected = []

    async def understand(self, data):
        self.calls.append("understand")
        return {"intent": "chain", "goals": ["赠种", "帮助", "任职"], "anchor": "简宁"}

    async def act(self, data):
        self.calls.append("act")
        if data["goal"] == 1:
            return {"tool": "relations"}
        person = "江堤" if data["goal"] == 2 else "穆禾"
        source = next(i for i, text in data["evidence"].items() if person in text)
        return {
            "tool": "relations" if person == "江堤" else "person",
            "source": source,
            "term": person,
        }

    async def analyze(self, data):
        self.calls.append("analyze")
        self.selected = [
            [i for i, text in data["evidence"].items() if term in text]
            for term in ("送给江堤", "帮助穆禾", "速记员")
        ]
        return {"support": self.selected}

    async def reflect(self, data):
        self.calls.append("reflect")
        # Force a partial choice on rollback. The runtime must refuse it.
        return evidence(*(ids[0] for ids in data["support"] if ids))


@pytest.mark.parametrize("selection", [None, Span(101, 103)])
def test_issue_43_three_sources_and_rollback(tmp_path, selection):
    story, cases = load_story("seed")
    store = Store(tmp_path, "workflow")
    with closing(store.db):
        book = store.add("seed.txt", story)
        for case in cases:
            book = store.progress(
                book["id"], Change(revision=book["revision"], cursor=case["cursor"], confirm=True)
            )
            model = SeedPlan()
            agent = ReadingAgent(store, model)
            answer = asyncio.run(
                agent.run(book["id"], book["revision"], selection, case["question"])
            )
            # Both checkpoints must enter planning. The incomplete checkpoint
            # stops at the coverage check, before any selection can hide the gap.
            assert model.calls[:4] == ["understand", "act", "act", "act"]
            if case["evidence"]:
                assert model.calls[4:] == ["analyze", "reflect"]
                assert model.selected[-1]
            else:
                assert not model.calls[4:] and model.selected == []
            assert answer["engine"] == "model" and not answer["fallback"]
            assert [[item["start"], item["end"]] for item in answer["items"]] == case["evidence"]
            assert answer["status"] == ("EVIDENCE" if case["evidence"] else "INSUFFICIENT")
