"""Model-directed literal recall over real prefix indexes, including misses and rewrites."""

import asyncio
from contextlib import closing

import pytest
from pydantic import ValidationError

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span, ToolAction
from backend.reading_agent.llm.schemas import action_schema
from backend.reading_agent.runtime import state
from backend.storage import Store
from backend.text import Problem
from scripts.evidence_diagnostics import capture
from tests.agent.workflow import WorkflowStub

SEARCH = {"tool": "search"}
QUESTION = "赵青把铜铃交给谁？"
HIDDEN = "未读的城门在东侧。"


def hinted(*terms, **fields):
    return {**SEARCH, "query_terms": list(terms), **fields}


class Reader(WorkflowStub):
    """Script actions only. Select by the literal passages actually returned."""

    def __init__(self, actions, *required, goals=1, anchor="赵青"):
        super().__init__(steps=goals, anchor=anchor)
        self.actions = iter(actions)
        self.required = required
        self.plans = []
        self.analyses = []
        self.reviews = []

    async def act(self, data):
        self.plans.append(data)
        action = next(self.actions)
        if isinstance(action, Exception):
            raise action
        return action

    async def analyze(self, data):
        self.analyses.append(data)
        lines = {line: eid for eid, line in data["evidence"].items()}
        ids = (
            [lines[line] for line in self.required]
            if all(line in lines for line in self.required)
            else []
        )
        return {"support": [ids for _ in data["goals"]]}

    async def reflect(self, data):
        self.reviews.append(data)
        if not all(data["support"]):
            return {"status": "INSUFFICIENT"}
        return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "1")
    db = Store(tmp_path, "rules")
    with closing(db.db):
        yield db


def ask(store, text, model, question=QUESTION, *, selected=False, suffix=HIDDEN):
    key = store.add("temporary.txt", (text + suffix).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    sel = Span(0, 2) if selected else None
    result = asyncio.run(ReadingAgent(store, model).run(key, 1, sel, question))
    assert suffix not in str(result)
    if model:
        assert suffix not in str([model.plans, model.analyses, model.reviews])
    return result


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "line",
    [
        "赵青把铜铃交给了宋山。",
        "赵青把铜铃递给了宋山。",
        "赵青将铜铃托付给宋山。",
        "赵青把铜铃塞到了宋山手里。",
    ],
)
def test_generic_recall_survives_verb_change_with_no_hints(store, monkeypatch, line, selected):
    def offline_only(*args, **kwargs):
        pytest.fail("Model invoked offline semantic retrieval")

    monkeypatch.setattr(state, "offline_candidates", offline_only)
    model = Reader([SEARCH], line)
    result = ask(store, line, model, selected=selected)
    assert result["steps"] == [{"tool": "search", "source": "", "ids": ["E1"]}]
    assert model.analyses[0]["evidence"] == {"E1": line}
    assert len(model.plans) == len(model.reviews) == 1
    assert [i["text"] for i in result["items"]] == [line]


@pytest.mark.parametrize("selected", [False, True])
def test_rewrite_finds_distant_passage_without_losing_original_hit(store, selected):
    noise = "赵青在库房点灯。"
    target = "赵青把铜铃搁进了漆匣。"
    half = (noise + "\n") * 200
    text = half + target + "\n" + half
    q = "赵青在库房把东西放到了哪里？"
    original = Reader([SEARCH], target)
    rewritten = Reader([hinted("搁进", "收进")], target)
    before = ask(store, text, original, q, selected=selected)
    after = ask(store, text, rewritten, q, selected=selected)
    assert not before["items"] and target not in original.analyses[0]["evidence"].values()
    assert after["items"][0]["start"] == len(half)
    assert after["items"][0]["text"] == target
    assert len(before["steps"]) == len(after["steps"]) == 1
    assert len(original.analyses[0]["evidence"]) == len(rewritten.analyses[0]["evidence"]) == 4
    assert list(rewritten.analyses[0]["evidence"].values()).count(noise) == 3
    for model in (original, rewritten):
        assert model.analyses[0]["evidence"]["E1"] == noise
        assert len(model.plans) == 1


def test_single_question_clue_can_reach_an_independent_chapter(store):
    first = "赵青在城外等候。"
    other = "包裹被塞进了墙缝。"
    model = Reader([SEARCH])
    text = first + "\n第二章 入夜\n" + other
    result = ask(store, text, model, "赵青将包裹藏在哪里？", selected=True)
    assert set(model.analyses[0]["evidence"].values()) == {first, other}
    assert not result["items"] and not result["fallback"]


def test_unbound_clues_are_independent_and_stable_across_suffix_changes(store):
    lines = ["宋山在渡口拾起一封信。", "当晚，有人打开了信封。"]
    runs = []
    for terms, suffix in [
        (["拾起", "信封"], "新信封被拆开。"),
        (["信封", "拾起"], "有人拾起小船。"),
    ]:
        model = Reader([hinted(*terms)], lines[0], anchor="")
        result = ask(store, "\n".join(lines), model, "谁在渡口捡到了那封信？", suffix=suffix)
        assert not model.plans[0]["anchor"] and model.plans[0]["tools"] == ("search",)
        assert set(model.analyses[0]["evidence"].values()) == set(lines)
        assert result["items"][0]["text"] == lines[0]
        runs.append((model.plans, model.analyses, model.reviews, result["items"]))
    assert runs[0] == runs[1]


def test_unbound_search_can_rewrite_original_question_after_a_hit(store):
    first = "有人坐在渡口。"
    last = "一张纸笺压在石头下。"
    question = "谁在渡口捡到了那封信？"
    model = Reader([SEARCH, hinted("石头")], anchor="", goals=2)
    result = ask(store, first + "\n第二章 清晨\n" + last, model, question)
    follow = model.plans[1]
    assert not follow["anchor"] and follow["evidence"] == {"E1": first}
    branch = action_schema(follow)["anyOf"][0]
    assert set(branch["properties"]) == {"tool", "query_terms"}
    assert branch["properties"]["tool"]["enum"] == ["search"]
    assert last in model.analyses[0]["evidence"].values()
    assert not result["items"] and not result["fallback"]


def test_source_authorizes_cross_chapter_hop_not_the_hint(store):
    first = "赵青将铜铃托付给宋山。"
    last = "到了客栈，宋山把它收进了木柜的夹层。"
    lead = "第一章 城门\n" + first + "\n第二章 客栈\n"
    text = lead + last
    key = store.add("story.txt", text.encode())["id"]
    actions = [hinted("托付"), hinted("收进", "藏", source="E1", term="宋山")]
    for rev, cursor in enumerate((len(text), len(lead), len(text))):
        store.progress(key, Change(revision=rev, cursor=cursor, confirm=True))
        model = Reader(actions, first, last, goals=2)
        question = "赵青把铜铃交给谁，接手者将它藏在何处？"
        result = asyncio.run(ReadingAgent(store, model).run(key, rev + 1, None, question))
        assert result["steps"][1]["source"] == "E1"
        assert model.plans[1]["observations"][0]["query_terms"] == ["托付"]
        analysis = model.analyses[0]
        assert "query_terms" not in str(analysis)
        if cursor == len(text):
            assert analysis["origins"]["E2"] == [["E1"]]
            assert [q["text"] for q in result["items"]] == [first, last]
        else:
            assert last not in str([model.plans, model.analyses, result])
            assert not result["items"]


@pytest.mark.parametrize(
    "next_action,reason",
    [
        ({"tool": "finish"}, "finish"),
        (SEARCH, "duplicate"),
        (hinted("找寻", " 找寻 "), "duplicate"),
        (hinted("窗台"), "no_new_evidence"),
        (hinted("鞋底"), None),
    ],
)
def test_empty_search_allows_one_decision_without_a_fictitious_source(store, next_action, reason):
    line = "宋山把银票收进鞋底。"
    model = Reader([hinted("找寻"), next_action], line, anchor="")
    with capture() as trace:
        result = ask(store, line, model, "隐匿物件的地点？")
    trace.finish(result)
    assert len(model.plans) == 2 and result["tools"].count("replan") == 1
    second = model.plans[1]
    assert second["rewrite_only"] and second["replan_source"] == "" and not second["evidence"]
    assert second["tools"] == ("search",) and second["remaining"] == 3
    assert second["observations"][0]["new_ids"] == []
    search, finish = action_schema(second)["anyOf"]
    assert search["required"] == ["tool", "query_terms"]
    assert list(search["properties"]) == ["tool", "query_terms"]
    assert finish["properties"]["tool"]["enum"] == ["finish"]
    assert not result["fallback"]
    if reason:
        assert not result["items"] and not model.analyses
        assert trace.attempts[0]["reviews"][-1]["reason"] == reason
    else:
        assert [i["text"] for i in result["items"]] == [line]
        assert model.analyses[0]["observations"][-1]["new_ids"] == ["E1"]
        assert not model.reviews[0]["can_replan"]
    assert len(result["steps"]) == (1 if reason in {"finish", "duplicate"} else 2)


@pytest.mark.parametrize("disabled", ["switch", "budget"])
def test_empty_search_respects_existing_budgets(store, monkeypatch, disabled):
    if disabled == "switch":
        monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "0")
    else:
        monkeypatch.setattr(state, "MAX_STEPS", 1)
    model = Reader([SEARCH], anchor="")
    result = ask(store, "门外下着雨。", model, "银票藏在哪？")
    assert len(model.plans) == len(result["steps"]) == 1
    assert not result["items"] and "replan" not in result["tools"]


def test_same_anchor_reorders_and_duplicates_do_not_consume_a_lookup(store):
    line = "赵青拿到了铜铃。"
    model = Reader([hinted("取走", "得到"), hinted(" 得到 ", "取走", "取走")], line, goals=2)
    result = ask(store, line, model)
    assert len(model.plans) == 2 and len(result["steps"]) == 1
    assert not model.reviews[0]["can_replan"]
    assert not result["fallback"]


@pytest.mark.parametrize(
    "invalid",
    [
        hinted("词", source="E9", term="赵青"),
        hinted("词", source="E1", term="作者猜测"),
        hinted("词", term="作者猜测"),
        {"tool": "person", "query_terms": ["人名"]},
        {"tool": "finish", "query_terms": ["人名"]},
        {**hinted("短词"), "cursor": 123},
    ],
)
def test_hints_do_not_authorize_anchors_or_other_operations(store, invalid):
    model = Reader([hinted("作者猜测"), invalid], goals=2)
    result = ask(store, "赵青收到了一封信。", model)
    assert result["engine"] == "model" and not result["fallback"]
    assert not result["items"] and len(result["steps"]) == 1
    assert "作者猜测" not in str(result)


@pytest.mark.parametrize(
    "terms",
    [
        [],
        [""],
        ["  "],
        ["a b"],
        ["甲" * 13],
        ["\u0344" * 7],
        ["甲", "乙", "丙", "丁"],
        "赵青",
        [None],
        ["\x00"],
    ],
)
def test_hint_limits(terms):
    with pytest.raises(ValidationError):
        ToolAction.model_validate({**SEARCH, "query_terms": terms})


def test_selection_in_a_heading_still_searches_read_passages(store):
    title = "第一章 赵青\n"
    line = "那枚铜铃沾满了尘土。"
    key = store.add("chapter.txt", (title + line).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(title + line), confirm=True))
    start = title.index("赵青")
    model = Reader([SEARCH], line)
    result = asyncio.run(
        ReadingAgent(store, model).run(key, 1, Span(start, start + 2), "赵青的铜铃是什么样的？")
    )
    assert model.analyses[0]["evidence"] == {"E1": line}
    assert [i["text"] for i in result["items"]] == [line]


def test_terms_are_literal_and_query_schema_is_search_only(store):
    model = Reader([hinted(".*", "[a-z]", "1=1"), {"tool": "finish"}], anchor="")
    result = ask(store, "赵青收到了一封信。", model, "银票藏在哪？")
    assert not result["items"] and not model.analyses
    data = {
        "tools": ["search", "person"],
        "evidence": {"E1": "赵青与宋山同行。"},
        "anchor": "赵青",
        "replan_source": None,
    }
    branches = action_schema(data)["anyOf"]
    for branch in branches:
        fields = branch["properties"]
        if "query_terms" in fields:
            assert fields["tool"]["enum"] == ["search"]
            assert fields["query_terms"]["maxItems"] == 3
            assert fields["query_terms"]["items"]["maxLength"] == 12
        else:
            assert "search" not in fields["tool"]["enum"]


@pytest.mark.parametrize("change", ["rewind", "delete"])
def test_progress_change_during_rewrite_wins_over_timeout(store, change):
    text = "宋山把银票收进鞋底。"
    key = store.add("delayed.txt", text.encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(text), confirm=True))

    class Delayed(Reader):
        async def act(self, data):
            if not data["observations"]:
                return SEARCH
            assert data["rewrite_only"] and data["evidence"] == {}
            if change == "rewind":
                store.progress(key, Change(revision=1, cursor=0, confirm=True))
            else:
                store.delete(key)
            raise TimeoutError

    model = Delayed([], anchor="")
    with pytest.raises(Problem) as err:
        asyncio.run(ReadingAgent(store, model).run(key, 1, None, "隐匿物件的地点？"))
    assert err.value.code == ("SCOPE_CHANGED" if change == "rewind" else "BOOK_NOT_FOUND")
    assert not model.analyses


def test_rewrite_timeout_starts_clean_rules_in_original_scope(store):
    text = "赵青将铜铃托付给宋山。"
    plain = ask(store, text, None)
    model = Reader([hinted("秘密改写"), TimeoutError()], goals=2)
    result = ask(store, text, model)
    assert model.plans[-1]["evidence"] and model.plans[-1]["observations"][0]["query_terms"] == [
        "秘密改写"
    ]
    assert result["fallback"] == "timeout" and result["engine"] == "rules"
    assert result["steps"] == plain["steps"] and result["items"] == plain["items"]
    assert "秘密改写" not in str(result)
    assert result["tools"].count("fallback") == 1


def test_rewritten_miss_cannot_trigger_reselection_or_another_replan(store, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")

    class Repeat(Reader):
        allow_reselection = True

        async def reflect(self, data):
            assert not data["can_replan"]
            self.reviews.append(data)
            return {
                "status": "REPLAN",
                "gap": "missing_link",
                "need": "核实物品去向",
                "missing_goal": 1,
                "source": "E1",
            }

    model = Repeat([SEARCH, hinted("鞋底")], anchor="")
    result = ask(store, "宋山把银票收进鞋底。", model, "隐匿物件的地点？")
    assert not result["items"] and len(model.reviews) == 1
    assert len(model.plans) == len(result["steps"]) == 2
    assert result["tools"].count("replan") == 1 and not result["fallback"]


def test_empty_search_retry_spends_the_local_reselection_budget(store, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")

    class Partial(Reader):
        allow_reselection = True

        async def reflect(self, data):
            self.reviews.append(data)
            assert data["can_select"] and not data["can_replan"]
            return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    lines = ["宋山取出了银票。", "他把银票塞进鞋底。"]
    model = Partial([SEARCH, hinted("银票")], *lines, anchor="")
    result = ask(store, "\n".join(lines), model, "隐匿物件的地点？")
    assert len(model.reviews) == 1 and not result["items"]
    assert result["tools"].count("replan") == 1 and "reselect" not in result["tools"]


def test_rewrites_reuse_event_checks_only_inside_the_same_attempt(store, monkeypatch):
    from backend.reading_agent.tools import registry

    visits = []
    original = registry.event_edges

    def check(target, *args, **kwargs):
        visits.append(target.term)
        return original(target, *args, **kwargs)

    monkeypatch.setattr(registry, "event_edges", check)
    for book, recipient in enumerate(("宋山", "张园"), 1):
        line = f"赵青把铜铃递给了{recipient}。"
        model = Reader([SEARCH, hinted("递给")], line, goals=2)
        result = ask(store, line, model)
        assert [i["text"] for i in result["items"]] == [line]
        assert result["tools"].count("search") == 2
        assert visits == ["赵青"] * book


def test_no_new_evidence_after_rewrite_stops_without_second_review(store):
    class Again(Reader):
        async def reflect(self, data):
            self.reviews.append(data)
            return {
                "status": "REPLAN",
                "gap": "missing_link",
                "need": "核实物品去向",
                "missing_goal": 1,
            }

    model = Again([SEARCH, hinted("递给")])
    result = ask(store, "赵青把铜铃递给宋山。", model)
    assert not result["items"] and len(model.reviews) == 1
    assert [s["ids"] for s in result["steps"]] == [["E1"], ["E1"]]
    assert not result["fallback"] and result["tools"].count("replan") == 1


def test_both_ordinary_and_rewritten_search_observe_budget_and_intermediate_ids(store):
    text = "\n".join(f"赵青第{i}次把铜铃放进木盒。" for i in range(64))
    model = Reader([SEARCH, hinted("木盒"), hinted("放进")], goals=3)
    result = ask(store, text, model)
    assert not result["items"] and len(model.plans) == 3
    seen = set()
    for index, payload in enumerate([*model.plans[1:], model.analyses[0]], 1):
        assert len(payload["evidence"]) <= 8
        assert sum(map(len, payload["evidence"].values())) + payload["remaining_chars"] == 2200
        assert len(payload["evidence"]) + payload["remaining_quotes"] == 8
        assert payload["remaining"] == (4 - index if payload["remaining_quotes"] else 0)
        step = payload["observations"][-1]
        assert set(step["new_ids"]) == set(step["ids"]) - seen
        seen.update(step["ids"])


def test_raw_text_recall_coexists_with_events_even_after_indexing(store):
    first = "钱雨把银铃交给韩宁。"
    second = "韩宁把银铃交给林成。"
    extra = "林成在柜子里放好了银铃。"
    text = f"{first}\n{second}\n{extra}"
    key = store.add("example.txt", text.encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    for ready in (False, True):
        if ready:
            while job := store.claim():
                store.finish(job, [])
        model = Reader([hinted("柜子")], second, anchor="银铃")
        result = asyncio.run(ReadingAgent(store, model).run(key, 1, None, "银铃最近一次交给了谁？"))
        assert result["tools"].count("search") == 1 and "memory" not in result["tools"]
        assert set(model.analyses[0]["evidence"].values()) == {first, second, extra}
        assert [q["text"] for q in result["items"]] == [second]
