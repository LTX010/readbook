"""Exercise model-directed actions, actual prefix lookups and independent provenance checks."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.llm.schemas import action_schema
from backend.reading_agent.tools.registry import READ_TOOLS
from backend.storage import Store
from backend.text import Problem
from scripts.evidence_diagnostics import capture
from tests.agent.workflow import WorkflowStub

ALL = ("search", "person", "relations", "memory", "first", "previous")
FIRST = "赵青在渡口下了船。"
SECOND = "赵青到客栈投宿。"
INITIAL = FIRST + "\n" + SECOND
HANDOFF = "赵青把铜铃递给了宋山。"
EARLY = "宋山从北门入城。"
Q = "赵青把铜铃交给了谁，那个人头一回亮相是什么时候？"
SEARCH = {"tool": "search"}
FINISH = {"tool": "finish"}


class Planner(WorkflowStub):
    """Control only model responses. Actual action payloads are captured before execution."""

    def __init__(
        self, *actions, anchor="", intent="search", goals=None, positions=(), support=None
    ):
        super().__init__(anchor=anchor, intent=intent)
        self.actions = iter(actions)
        self.goals = goals or ["查证"] * len(actions)
        self.positions = list(positions)
        self.support = support
        self.plans = []
        self.analyses = []

    async def understand(self, data):
        self.initial = data
        return dict(await super().understand(data), goals=self.goals, positions=self.positions)

    async def act(self, data):
        self.plans.append(data)
        action = next(self.actions)
        return action(data) if callable(action) else action

    async def analyze(self, data):
        self.analyses.append(data)
        if self.support is not None:
            return {"support": self.support}
        return await super().analyze(data)

    async def reflect(self, data):
        if not all(data["support"]):
            return {"status": "INSUFFICIENT"}
        return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")
    db = Store(tmp_path, "rules")
    with closing(db.db):
        yield db


def book(store, text, suffix="\n未读章节中的暗号。"):
    key = store.add("planner.txt", (text + suffix).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    return key


def run(store, model, text, question, sel=None, **kwargs):
    key = book(store, text, **kwargs)
    result = asyncio.run(ReadingAgent(store, model).run(key, 1, sel, question))
    assert result["engine"] == "model" and result["fallback"] is None
    assert all(set(step) == {"tool", "ids", "source"} for step in result["steps"])
    return result


def assert_permissions(data, root, follow=(), sources=()):
    """Decode the actual JSON Schema independently of the permission implementation."""
    assert data["root_tools"] == root and data["source_tools"] == follow
    assert data["allowed_sources"] == sources
    assert set(data["tools"]) == set(data["capabilities"]) == set(root + follow)
    assert "reference_terms" not in data and "memory_capability" not in data
    by_source = {"": set()}
    for variant in action_schema(data)["anyOf"]:
        fields = variant["properties"]
        names = fields["tool"]["enum"]
        assert variant["additionalProperties"] is False
        if "source" in fields:
            assert {"source", "term"} <= set(variant["required"])
            assert "enum" not in fields["term"]
        else:
            assert "term" not in fields
        for source in fields.get("source", {}).get("enum", [""]):
            by_source.setdefault(source, set()).update(names)
    assert by_source == {"": {*root, "finish"}, **{s: set(follow) for s in sources}}


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "q",
    [
        "赵青第一次在哪里出现？",
        "赵青头一次在哪里出现？",
        "赵青首次出现在哪里？",
        "赵青头一回亮相是在什么地方？",
    ],
)
def test_first_appearance_paraphrases_use_real_lookup(store, q, selected):
    model = Planner({"tool": "first"}, anchor="赵青", intent="first")
    result = run(store, model, INITIAL, q, Span(10, 12) if selected else None)
    assert model.initial["anchor"] == ("赵青" if selected else "")
    assert tuple(model.initial["capabilities"]) == ALL
    assert_permissions(model.plans[0], ALL)
    assert result["steps"] == [{"tool": "first", "ids": ["E1"], "source": ""}]
    assert [(q["start"], q["end"], q["text"]) for q in result["items"]] == [(0, 9, FIRST)]


@pytest.mark.parametrize("tool", ALL)
@pytest.mark.parametrize(
    "question",
    [
        "陈星的老师把笔借给谁？",
        "教陈星的人把笔借给谁？",
        "陈星用了几号柜子，后来它被搬到了哪里？",
        "陈星上次在哪提到？",
    ],
)
def test_role_number_and_position_words_never_gate_an_authorized_tool(store, tool, question):
    text = "陈星进门。\n许安是陈星的老师。\n许安把笔借给江兰。"
    start = text.rindex("陈星")
    model = Planner({"tool": tool}, intent="relations", support=[[]])
    result = run(store, model, text, question, Span(start, start + 2))
    assert_permissions(model.plans[0], ALL)
    assert [step["tool"] for step in result["steps"]] == [tool]


@pytest.mark.parametrize(
    "goal",
    [
        "查接手者的职业",
        "查接手者靠什么谋生",
        "查接手者藏东西的地点",
        "查接手者把东西放哪儿",
        "核实其营生",
    ],
)
def test_model_goal_text_does_not_change_a_sourced_lookup(store, goal):
    model = Planner(
        {"tool": "person"},
        {"tool": "memory", "source": "E1", "term": "宋山"},
        anchor="赵青",
        intent="chain",
        goals=["查起点", goal],
        support=[[], []],
    )
    result = run(store, model, HANDOFF, "赵青把铜铃交给谁，后来对方做了什么？")
    assert_permissions(model.plans[1], ALL, ALL, ("E1",))
    assert result["steps"][1]["tool"] == "memory" and result["steps"][1]["source"] == "E1"


@pytest.mark.parametrize("name", ["", "陈星"])
def test_empty_or_unseen_anchor_searches_first_and_can_bind_from_evidence(store, name):
    model = Planner(SEARCH, {"tool": "person", "source": "E1", "term": "宋山"}, anchor=name)
    question = "赵青把铜铃托付给陈星了吗？"
    result = run(store, model, HANDOFF, question, suffix="\n陈星终于出现了。")
    assert not model.initial["anchor"] and not model.plans[0]["anchor"]
    assert_permissions(model.plans[0], ("search",))
    assert_permissions(model.plans[1], ("search",), ALL, ("E1",))
    assert result["steps"][-1]["source"] == "E1"
    assert "终于出现" not in str((model.plans, model.analyses, result))


@pytest.mark.parametrize("tool", ALL[1:])
def test_unbound_root_cannot_use_sourced_tools_without_a_source(store, tool):
    model = Planner(SEARCH, {"tool": tool})
    result = run(store, model, HANDOFF, Q)
    assert_permissions(model.plans[1], ("search",), ALL, ("E1",))
    assert len(result["steps"]) == 1 and not result["items"] and not model.analyses


def test_a_literal_object_on_a_relation_is_not_limited_to_its_endpoints(store):
    line = "赵青把铜铃交给了宋山。"
    model = Planner(
        {"tool": "relations"}, {**SEARCH, "source": "E1", "term": "铜铃"}, anchor="赵青"
    )
    result = run(store, model, line, "赵青把铜铃交给谁？")
    data = model.plans[1]
    assert data["observations"][0]["links"][0]["object"] == "宋山"
    assert_permissions(data, ALL, ALL, ("E1",))
    assert result["steps"][1] == {"tool": "search", "source": "E1", "ids": ["E1"]}


@pytest.mark.parametrize("term", ["铜宋", "宋山的职业", "未读章节", "宋 山", "甲" * 25])
def test_a_free_term_still_requires_contiguous_visible_text(store, term):
    model = Planner(SEARCH, {"tool": "person", "source": "E1", "term": term}, anchor="赵青")
    result = run(store, model, HANDOFF, Q)
    assert len(result["steps"]) == 1 and not result["items"] and not model.analyses


def test_previous_is_relative_to_the_original_selection_even_when_model_suggests_another(store):
    lines = ["赵青见到了宋山。", "赵青离开此地。", "赵青回到渡口。"]
    text = "\n".join(lines)
    for line, expected in zip(lines, [[], lines[:1], lines[1:2]], strict=True):
        pos = text.index(line)
        model = Planner({"tool": "previous"}, anchor="宋山", intent="previous")
        result = run(store, model, text, "此前最近一处写他的是哪句？", Span(pos, pos + 2))
        assert model.plans[0]["anchor"] == "赵青"
        assert [i["text"] for i in result["items"]] == expected


@pytest.mark.parametrize("tool", ["first", "previous"])
@pytest.mark.parametrize("wrong", ["source", "tool", "id", "goal", "none"])
def test_multi_goal_proof_binds_each_location_to_the_right_source_and_goal(store, tool, wrong):
    text = "第一章 城外\n" + EARLY + "\n第二章 进城\n" + HANDOFF
    action = {"tool": tool, "source": "E1", "term": "宋山"}
    if wrong == "source":
        action = {"tool": tool}
    elif wrong == "tool":
        action["tool"] = "person"
    model = Planner(
        SEARCH,
        action,
        anchor="赵青",
        intent="chain",
        goals=["交接", "查原词位置"],
        positions=[{"goal": 1 if wrong == "goal" else 2, "tool": tool, "target": "source"}],
        support=[["E1"], ["E1" if wrong == "id" else "E2"]],
    )
    result = run(
        store, model, text, Q if tool == "first" else "赵青把铜铃交给谁，对方上一次亮相在哪？"
    )
    if wrong == "none":
        assert [i["text"] for i in result["items"]] == [EARLY, HANDOFF]
        assert model.analyses[0]["origins"]["E2"] == [["E1"]]
    else:
        assert not result["items"]


@pytest.mark.parametrize("intent", ["first", "previous"])
def test_unrelated_real_text_cannot_certify_an_explicit_position_intent(store, intent):
    model = Planner(SEARCH, anchor="赵青", intent=intent, support=[["E1"]])
    result = run(store, model, INITIAL, "能翻到赵青那一段吗？")
    assert result["steps"][0]["ids"] and not result["items"]


def test_even_a_real_position_tool_cannot_certify_a_forged_location(store, monkeypatch):
    from backend.reading_agent.tools.search import ReadingTools

    original = ReadingTools.mentions

    def corrupt(self, before=None):
        result = original(self, before)
        result["first"] = self.prefix.excerpt(10, 12)
        return result

    monkeypatch.setattr(ReadingTools, "mentions", corrupt)
    model = Planner({"tool": "first"}, anchor="赵青", intent="first")
    result = run(store, model, INITIAL, "赵青头一回亮相是在什么地方？")
    assert model.analyses[0]["evidence"] == {"E1": SECOND}
    assert not result["items"]


def test_last_mention_alone_is_not_an_event_proof(store):
    model = Planner({"tool": "previous"}, anchor="银铃", intent="previous")
    result = run(store, model, "银铃落在桌上。\n韩宁把银铃交给宋山。", "银铃最近一次交给了谁？")
    assert model.analyses[0]["evidence"] == {"E1": "银铃落在桌上。"}
    assert not result["items"]


@pytest.mark.parametrize("state", ["not_ready", "miss", "hit", "disabled"])
def test_memory_status_and_a_model_chosen_change_of_tool(store, monkeypatch, state):
    if state == "disabled":
        monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0")
    line = "银铃放进木盒。" if state == "miss" else "钱雨把银铃交给韩宁。"
    key = book(store, line)
    if state != "not_ready":
        while job := store.claim():
            store.finish(job, [])

    def react(data):
        step = data["observations"][0]
        assert step["outcome"] == state
        return FINISH if step["ids"] else SEARCH

    model = Planner({"tool": "memory"}, react, anchor="银铃")
    result = asyncio.run(ReadingAgent(store, model).run(key, 1, None, "银铃最近一次交给谁？"))
    allowed = tuple(t for t in ALL if state != "disabled" or t != "memory")
    assert_permissions(model.plans[0], allowed)
    assert tuple(model.initial["capabilities"]) == allowed
    assert not result["fallback"]
    if state == "disabled":
        assert not result["steps"] and not result["items"] and len(model.plans) == 1
    elif state == "hit":
        assert [s["tool"] for s in result["steps"]] == ["memory"]
        assert result["items"][0]["text"] == line
    else:
        assert [s["tool"] for s in result["steps"]] == ["memory", "search"]
        assert line in model.analyses[0]["evidence"].values()


def test_tampering_with_offer_or_disabling_memory_before_dispatch_cannot_grant_access(
    store, monkeypatch
):
    for enabled in ("0", "1"):
        monkeypatch.setenv("ENABLE_EVENT_MEMORY", enabled)

        def mutate(data):
            data["tools"] = ALL
            data["root_tools"] = ALL
            monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0")
            return {"tool": "memory"}

        model = Planner(mutate, anchor="赵青")
        result = run(store, model, HANDOFF, Q)
        assert not result["steps"] and not result["items"] and "memory" not in result["tools"]


def test_source_replan_is_bound_to_the_requested_id(store):
    class Retry(Planner):
        async def reflect(self, data):
            return {
                "status": "REPLAN",
                "gap": "missing_link",
                "need": "核实出现的位置",
                "missing_goal": 1,
                "source": "E1",
            }

    for extra in ({}, {"source": "E2", "term": "赵青"}):
        model = Retry(
            SEARCH, {"tool": "first", **extra}, anchor="赵青", goals=["查位置"], support=[[]]
        )
        result = run(store, model, INITIAL, "赵青曾经去了哪里？")
        retry = model.plans[1]
        assert set(retry["evidence"]) == {"E1", "E2"}
        assert_permissions(retry, (), ALL, ("E1",))
        assert not result["items"] and len(result["steps"]) == 1


@pytest.mark.parametrize("fault", ["rewind", "delete"])
def test_late_sourced_action_loses_permission_before_lookup(store, fault):
    text = EARLY + "\n第二章 船边\n" + HANDOFF
    key = book(store, text)

    def delayed(data):
        assert data["allowed_sources"] == ("E1",)
        if fault == "rewind":
            store.progress(key, Change(revision=1, cursor=len(EARLY), confirm=True))
        else:
            store.delete(key)
        return {"tool": "first", "source": "E1", "term": "宋山"}

    model = Planner(SEARCH, delayed, anchor="赵青")
    with pytest.raises(Problem) as exc:
        asyncio.run(ReadingAgent(store, model).run(key, 1, None, Q))
    assert exc.value.code == ("SCOPE_CHANGED" if fault == "rewind" else "BOOK_NOT_FOUND")
    assert not model.analyses


def test_planning_and_late_sources_are_isolated_across_books_and_suffixes(store):
    text = EARLY + "\n第二章 船边\n" + HANDOFF
    trials = []
    for suffix in ("\n苏禾在门外。", "\n赵青与宋山的秘密。"):
        model = Planner(SEARCH, {"tool": "first", "source": "E1", "term": "宋山"}, anchor="赵青")
        result = run(store, model, text, Q, suffix=suffix)
        assert [item["text"] for item in result["items"]] == [EARLY, HANDOFF]
        trials.append(
            (model.initial, model.plans, model.analyses, result["steps"], result["items"])
        )
    assert trials[0] == trials[1]
    other = Planner({"tool": "first", "source": "E1", "term": "宋山"}, anchor="赵青")
    result = run(store, other, INITIAL, Q)
    assert not result["steps"] and not result["items"] and HANDOFF not in str(other.plans)


def test_new_permissions_and_model_decisions_are_redacted_and_passive(store, monkeypatch):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0")
    runs = []
    for enabled in (False, True):
        model = Planner(
            {**SEARCH, "query_terms": ["秘密词"]},
            {"tool": "memory", "source": "E1", "term": "宋山"},
            anchor="赵青",
            goals=["受控任务", "追查"],
        )
        with capture(enabled) as trace:
            result = run(store, model, HANDOFF, Q)
        runs.append((model.initial, model.plans, result["tools"], result["steps"], result["items"]))
    assert runs[0] == runs[1]
    trace.finish(result)
    attempt = trace.attempts[0]
    assert attempt["failure"] == "tool_unavailable"
    last = attempt["calls"][-1]
    assert last["decision"] == "memory" and not last["accepted"]
    assert last["remaining"] == 3 and last["ms"] >= 0
    assert set(last["root_tools"]) == set(last["source_tools"]) == set(READ_TOOLS) - {"memory"}
    assert not any(
        x in str((attempt, result)) for x in ("赵青", "秘密词", "宋山", "受控任务", "追查")
    )


@pytest.mark.parametrize("tool", ["first", "previous"])
def test_a_later_real_hit_cannot_ride_along_with_a_position_proof(store, tool):
    model = Planner(
        {"tool": tool}, SEARCH, intent=tool, anchor="赵青", support=[["E1", "E2"], ["E1"]]
    )
    result = run(store, model, INITIAL, "能指给我赵青那一处吗？")
    assert set(model.analyses[0]["evidence"].values()) == {FIRST, SECOND}
    assert not result["items"]


@pytest.mark.parametrize("term, accepted", [("赵青", True), ("赵", False)])
def test_empty_root_can_follow_a_real_name_but_cannot_substitute_a_partial_name(
    store, term, accepted
):
    model = Planner(
        SEARCH,
        {"tool": "first", "term": term, "source": "E1"},
        anchor="",
        intent="first",
        support=[["E1"], ["E1"]],
    )
    result = run(store, model, FIRST, "赵青第一次在哪里出现？")
    assert result["steps"][1]["source"] == "E1"
    assert bool(result["items"]) == accepted


@pytest.mark.parametrize("fault", ["bad_name", "out_of_range", "repeated"])
def test_invalid_plans_never_dispatch_an_action_or_fall_back(store, fault):
    goal = {"goal": 2 if fault == "out_of_range" else 1, "tool": "first", "target": "anchor"}
    model = Planner(
        SEARCH,
        anchor="赵宋" if fault == "bad_name" else "赵青",
        positions=[goal, goal] if fault == "repeated" else [goal],
    )
    result = run(store, model, HANDOFF, Q)
    assert not model.plans and not result["steps"] and not result["items"]


def test_unchanged_tool_access_for_unread_suffix_and_memory_index_contents(store):
    line = "钱雨把银铃交给韩宁。"
    key = book(store, line)
    plans = []
    for ready in [False, True]:
        if ready:
            while job := store.claim():
                store.finish(job, [])
        model = Planner(FINISH, anchor="银铃")
        result = asyncio.run(ReadingAgent(store, model).run(key, 1, None, "银铃最近一次交给了谁？"))
        assert not result["steps"] and "memory" not in result["tools"] and not result["fallback"]
        plans.append((model.initial, model.plans))
    assert plans[0] == plans[1]
