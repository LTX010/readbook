"""Questions asked without highlighting text must still use the reading agent."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.storage import Store
from tests.agent.workflow import WorkflowStub

FIRST = "程青把木牌交给江河。"
SECOND = "江河把木牌转交给周宁。"
CHAIN = "程青把木牌交给谁，对方又转交给谁？"
STORY = FIRST + "\n第二章 送别\n" + SECOND


@pytest.fixture
def ask(tmp_path):
    db = Store(tmp_path, "rules")

    def run(text, question, model=None, cursor=None):
        key = db.add("story.txt", text.encode())["id"]
        if cursor is None:
            cursor = len(text)
        state = db.progress(key, Change(revision=0, cursor=cursor, confirm=True))
        agent = ReadingAgent(db, model)
        return asyncio.run(agent.run(key, state["revision"], None, question))

    try:
        yield run
    finally:
        db.db.close()


async def missing_support(data):
    return {"support": [[] for _ in data["goals"]]}


def selector(*ids, anchor=None):
    async def reflect(data):
        choices = ids or data["evidence"]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in choices]}

    return WorkflowStub(reflect=reflect, steps=3, intent="chain", anchor=anchor)


@pytest.mark.parametrize("mode", ["local", "plan", "partial", "fallback"])
def test_direct_chain_uses_observed_recipient(ask, mode):
    async def act(data):
        assert data["anchor"] == "程青"
        if not data["observations"]:
            return {"tool": "relations"}
        assert data["evidence"]["E1"] == FIRST
        if mode == "fallback":
            raise TimeoutError
        if len(data["observations"]) == 1:
            return {"tool": "relations", "source": "E1", "term": "江河"}
        return {"tool": "finish"}

    model = selector(*(["E2"] if mode == "partial" else ["E1", "E2"]), anchor="程青")
    model.act = act
    answer = ask(STORY, CHAIN, None if mode == "local" else model)
    assert answer["intent"] == "chain"
    assert answer["fallback"] == ("timeout" if mode == "fallback" else None)
    assert answer["engine"] == ("model" if mode in {"plan", "partial"} else "rules")
    first, second = answer["steps"]
    assert first["tool"] == second["tool"] == "relations"
    assert second["source"] in first["ids"]
    if mode == "partial":
        assert answer["status"] == "INSUFFICIENT" and not answer["items"]
    else:
        assert [item["text"] for item in answer["items"]] == [FIRST, SECOND]


@pytest.mark.parametrize(
    "text,question",
    [
        ("林安把木牌交给程青。", "程青把木牌交给谁？"),
        ("程青没有把木牌交给林安。", "程青把木牌交给谁？"),
        ("程青把名牌交给林安。", "程青把木牌交给谁？"),
        ("林安没有把木牌交给程青。", "谁把木牌交给程青？"),
        ("林安把木牌交给程青。", "谁把木牌交给林安？"),
        ("车票记载列车到站时间为九点。", "车票和时刻表上列车到站时间一致吗？"),
    ],
)
def test_direct_search_is_not_proof_even_when_model_selects_it(ask, text, question):
    async def act(data):
        return {"tool": "finish" if data["observations"] else "search"}

    model = selector()
    model.act = act
    model.analyze = missing_support
    for engine in (None, model):
        answer = ask(text, question, engine)
        assert answer["engine"] == ("model" if engine else "rules")
        assert answer["fallback"] is None
        assert answer["status"] == "INSUFFICIENT" and not answer["items"]


def test_direct_two_source_comparison_checks_the_model_subset(ask):
    lines = ["车票记载列车到站时间为九点。", "时刻表注明列车十点到站。"]
    question = "车票和时刻表上列车到站时间一致吗？"
    text = "\n".join(lines)
    assert [x["text"] for x in ask(text, question)["items"]] == lines
    partial = ask(text, question, selector("E1"))
    assert partial["engine"] == "model" and partial["status"] == "INSUFFICIENT"


def test_direct_scope_is_independent_of_unread_suffix(ask):
    payloads = []

    async def act(data):
        payloads.append(data)
        if not data["observations"]:
            return {"tool": "relations"}
        if len(data["observations"]) == 1:
            return {"tool": "relations", "source": "E1", "term": "江河"}
        return {"tool": "finish"}

    model = selector("E1", anchor="程青")
    model.act = act
    model.analyze = missing_support
    for suffix in (SECOND, "江河把木牌烧毁了。"):
        result = ask(FIRST + "\n" + suffix, CHAIN, model, len(FIRST) + 1)
        assert result["status"] == "INSUFFICIENT" and result["fallback"] is None
        assert result["steps"][-1]["ids"] == []
    assert len(payloads) == 6 and payloads[:3] == payloads[3:]
    assert "周宁" not in str(payloads) and "烧毁" not in str(payloads)
    assert ask(STORY, "程青最终会怎样？", model)["intent"] == "abstain"
    assert len(payloads) == 6


@pytest.mark.parametrize("tool", ["first", "previous", "relations"])
def test_unbound_tool_needs_a_source(ask, tool):
    async def act(data):
        assert data["anchor"] == ""
        return {"tool": tool}

    model = selector()
    model.act = act
    answer = ask("白露捡起了伞。", "谁捡起了伞？", model)
    assert answer["fallback"] is None and answer["engine"] == "model"
    assert not answer["items"] and not answer["steps"]


def test_unbound_search_can_follow_a_quote_but_not_substitute_an_unrelated_hit(ask):
    text = "白露在山下。\n白露捡起了伞。"

    async def act(data):
        if not data["observations"]:
            return {"tool": "search"}
        if len(data["observations"]) == 1:
            assert data["evidence"] == {"E1": "白露捡起了伞。"}
            return {"tool": "person", "source": "E1", "term": "白露"}
        assert data["evidence"]["E2"] == "白露在山下。"
        return {"tool": "finish"}

    async def analyze(data):
        return {"support": [["E1"] for _ in data["goals"]]}

    for eid in ("E1", "E2"):
        model = selector(eid)
        model.analyze = analyze
        model.act = act
        result = ask(text, "谁捡起了伞？", model)
        assert result["engine"] == "model" and result["fallback"] is None
        assert [s["tool"] for s in result["steps"]] == ["search", "person"]
        assert bool(result["items"]) == (eid == "E1")


def test_direct_three_step_lookup_and_incomplete_chain(ask):
    lines = ["周乔救下程青。", "程青说：“我现在用的名字是北辰。”", "北辰看管着粮仓。"]
    question = "周乔救下的人以什么名字看管粮仓？"
    text = "\n".join(lines)
    result = ask(text, question)
    assert [s["tool"] for s in result["steps"]] == ["relations", "search", "search"]
    assert [i["text"] for i in result["items"]] == lines
    assert not ask(text, question, cursor=text.index(lines[-1]))["items"]


@pytest.mark.parametrize(
    "text,question",
    [
        ("白露没有捡起伞。", "谁捡起了伞？"),
        ("听说白露捡起伞。", "谁捡起了伞？"),
        ("闻浩的化名是冬青。", "冬青和店主是同一个闻浩吗？"),
        ("陆遥说今天的维修工作至少需要两人。", "陆遥说维修南码头旧货轮的船舱至少需要几人？"),
        (FIRST, "程青把木牌交给谁，接手者将它放到哪里？"),
    ],
)
def test_direct_partial_match_is_not_sufficient(ask, text, question):
    assert ask(text, question)["status"] == "INSUFFICIENT"
