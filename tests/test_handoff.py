"""Require a sourced handoff and the same recipient's later action."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.storage import Store
from tests.agent.workflow import WorkflowStub

FIRST = "周岚把银钥匙交给林越。"
SECOND = "林越把银钥匙藏进了第三座灯塔的石壁里。"
QUESTION = "周岚把银钥匙交给了谁，接手者将它藏在哪里？"
GAP = "\n" + "海边下起了小雨。\n" * 500 + "第一百五十章 夜航\n"


@pytest.fixture
def ask(tmp_path):
    db = Store(tmp_path, "offline")

    def run(text, question=QUESTION, anchor=None, model=None, cursor=None):
        key = db.add("islands.txt", text.encode())["id"]
        db.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
        span = None
        if anchor:
            pos = text.index(anchor)
            span = Span(pos, pos + len(anchor))
        return asyncio.run(ReadingAgent(db, model).run(key, 1, span, question))

    yield run
    db.db.close()


@pytest.mark.parametrize("anchor", [None, "周岚", "银钥匙"])
def test_follow_recipient_across_chapters(ask, anchor):
    response = ask(FIRST + GAP + SECOND, anchor=anchor)
    assert [q["text"] for q in response["items"]] == [FIRST, SECOND]
    root, follow = response["steps"]
    assert root["source"] == "" and follow["source"] in root["ids"]
    assert follow["tool"] == "search"


@pytest.mark.parametrize("fallback", [False, True])
def test_selected_recipient_reuses_search_and_requires_both_quotes(ask, fallback):
    async def act(data):
        raise TimeoutError

    model = WorkflowStub(act=act) if fallback else None
    for tail in ("", SECOND):
        result = ask(FIRST + GAP + tail, anchor="林越", model=model)
        assert result["fallback"] == ("timeout" if fallback else None)
        assert [step["tool"] for step in result["steps"]] == ["search"]
        assert [q["text"] for q in result["items"]] == ([FIRST, SECOND] if tail else [])


def test_missing_item_cannot_be_used_as_a_wildcard(ask):
    question = QUESTION.replace("银钥匙", "一个")
    missing = FIRST.replace("银钥匙", "一个")
    for text in [missing + "\n林越没有把东西藏在屋里。", FIRST + GAP + SECOND]:
        assert ask(text, question)["status"] == "INSUFFICIENT"


def test_transfer_after_the_requested_action_does_not_invalidate_it(ask):
    later = SECOND + "林越随后把银钥匙交给许芒。"
    result = ask(FIRST + GAP + later)
    assert [item["text"] for item in result["items"]] == [FIRST, later]


@pytest.mark.parametrize(
    "text",
    [
        FIRST,
        SECOND,
        SECOND + "\n" + FIRST,
        "林越把银钥匙交给周岚。\n" + SECOND,
        "周岚从未把银钥匙交给林越。\n" + SECOND,
        "传言周岚把银钥匙交给林越。\n" + SECOND,
        "周岚把铜钥匙交给林越。\n" + SECOND,
        FIRST + "\n许芒把银钥匙藏在船上。",
        FIRST + "\n林越把铜钥匙藏在船上。",
        FIRST + "\n林越没有把银钥匙藏在船上。",
        FIRST + "\n听说林越把银钥匙藏在船上。",
        FIRST + "\n林越把银钥匙藏在哪里？",
        FIRST + "\n林越把银钥匙藏在屋里了吗。",
        FIRST + "\n林越把银钥匙藏进了",
        FIRST + "\n林越把银钥匙交给许芒。\n许芒把银钥匙藏在船上。",
        FIRST + "\n林越把银钥匙藏在船上。\n" + SECOND,
        FIRST + "\n周岚把银钥匙交给石宁。\n" + SECOND,
        FIRST + "\n林越把银钥匙交给许芒。\n" + SECOND,
        FIRST + "\n林越随后又把银钥匙交给许芒。\n" + SECOND,
        FIRST + "林越把银钥匙交给许芒。\n" + SECOND,
        FIRST + "\n林越把银钥匙交给许芒。" + SECOND,
        FIRST + "\n林越把银钥匙藏在船上是假的。",
        FIRST + "\n同名的林越住在海边。\n" + SECOND,
        FIRST + "\n林越把银钥匙藏在了某处。",
        FIRST + "\n林越把银钥匙藏在了哪里，无人知晓。",
        FIRST + "\n如果明天下雪，林越把银钥匙藏在船上。",
        FIRST + "\n林越把银钥匙藏在船上的说法没有证据。",
        FIRST + "\n林越把银钥匙藏进了船舱，又把银钥匙藏进了木柜。",
    ],
)
def test_no_partial_chain_or_unverified_alternative(ask, text):
    for anchor in [None, "银钥匙"]:
        result = ask(text, anchor=anchor)
        assert result["status"] == "INSUFFICIENT" and not result["items"]


@pytest.mark.parametrize("mode", ["full", "group", "first", "last", "invalid", "timeout"])
def test_selection_is_not_extended_and_bad_plans_start_over(ask, mode):
    async def act(data):
        if not data["observations"]:
            return {"tool": "search"}
        if mode == "timeout":
            raise TimeoutError
        if len(data["observations"]) == 1:
            root = next(i for i, text in data["evidence"].items() if text == FIRST)
            return {
                "tool": "search",
                "term": "无关词" if mode == "invalid" else "林越",
                "source": root,
            }
        return {"tool": "finish"}

    async def reflect(data):
        by_text = {t: i for i, t in data["evidence"].items()}
        if mode == "group":
            assert data["joint_candidates"]["G1"] == [by_text[FIRST], by_text[SECOND]]
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}
        ids = {
            "full": [by_text[FIRST], by_text[SECOND]],
            "first": [by_text[FIRST]],
            "last": [by_text[SECOND]],
        }[mode]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

    async def analyze(data):
        ids = {line: i for i, line in data["evidence"].items()}
        return {"support": [[ids[FIRST]], [ids[SECOND]], [ids[SECOND]]]}

    adapter = WorkflowStub(act=act, reflect=reflect, steps=3)
    adapter.analyze = analyze
    result = ask(FIRST + GAP + SECOND, model=adapter)
    assert result["fallback"] == ("timeout" if mode == "timeout" else None)
    if mode in {"first", "last", "invalid"}:
        assert result["status"] == "INSUFFICIENT"
    else:
        assert [item["text"] for item in result["items"]] == [FIRST, SECOND]


def test_rewind_and_unread_replacement(ask, tmp_path):
    lead = FIRST + GAP
    for tail in [SECOND, "林越把银钥匙送给周岚。"]:
        result = ask(lead + tail, cursor=len(lead))
        assert result["status"] == "INSUFFICIENT" and not result["items"]
    store = Store(tmp_path / "rewind", "rules")
    try:
        text = lead + SECOND
        key = store.add("trace.txt", text.encode())["id"]
        for rev, pos in enumerate((len(text), len(lead), len(text))):
            store.progress(key, Change(revision=rev, cursor=pos, confirm=True))
            result = asyncio.run(ReadingAgent(store).run(key, rev + 1, None, QUESTION))
            assert len(result["items"]) == (0 if pos == len(lead) else 2)
    finally:
        store.db.close()


def test_specific_transfer_verb_must_be_justified(ask):
    question = "周岚把银钥匙寄给谁，对方把它藏到哪里？"
    assert ask(FIRST + "\n" + SECOND, question)["status"] == "INSUFFICIENT"


@pytest.mark.parametrize("tail", ["住在哪个城市", "住在何处", "如何处理它", "是否签收"])
def test_questions_with_an_unverified_second_part_must_not_stop_at_first_edge(ask, tail):
    question = f"周岚把银钥匙交给谁，接手者{tail}？"
    for anchor in (None, "周岚"):
        assert ask(FIRST, question, anchor)["status"] == "INSUFFICIENT"


def test_a_single_explicit_role_statement_can_answer_both_parts(ask):
    fact = "许青是作家陆宁的学生。"
    for anchor in (None, "许青"):
        response = ask(fact, "许青与谁有师生关系，谁是学生？", anchor)
        assert [q["text"] for q in response["items"]] == [fact]


@pytest.mark.parametrize(
    "left,right,question",
    [
        (
            "宋琳把旧地图交给队长任舟。",
            "任舟把旧地图放在北岸的石台上。",
            "接过宋琳旧地图的人把它放在哪里？",
        ),
        ("商宁把手稿递给梅雨。", "梅雨替小舟还清了欠款。", "从商宁手中接过手稿的人还清了谁的债？"),
        (
            "任安把录音笔寄给陈霜。",
            "陈霜把录音笔锁进储物柜，钥匙交给陆欣保管。",
            "任安寄出的那件东西被锁在哪，谁保管柜门钥匙？",
        ),
    ],
)
def test_complete_consequences_need_both_quotes(ask, left, right, question):
    assert ask(left, question)["status"] == "INSUFFICIENT"
    result = ask(left + GAP + right, question)
    assert [q["text"] for q in result["items"]] == [left, right]


def test_same_item_is_required_even_when_the_question_repeats_it(ask):
    question = "周岚把银钥匙交给谁，对方后来把银钥匙藏在哪儿？"
    text = FIRST + GAP + SECOND
    assert len(ask(text, question)["items"]) == 2
    wrong = question.replace("后来把银", "后来把铜")
    assert ask(text, wrong, anchor="周岚")["status"] == "INSUFFICIENT"


def test_distinct_custody_question_requires_the_keeper_in_the_record(ask):
    question = "林涛借出的手稿被锁在哪里，柜门钥匙由谁保管？"
    first = "林涛把手稿借给邹齐。"
    last = "邹齐把手稿锁进三号柜，柜门钥匙由陶义保管。"
    for near_miss in [
        "邹齐把手稿锁进三号柜。",
        "邹齐把手稿锁进三号柜，隔壁柜的钥匙由陶义保管。",
        last.replace("手稿", "信件"),
    ]:
        assert ask(first + GAP + near_miss, question)["status"] == "INSUFFICIENT"
    assert len(ask(first + GAP + last, question)["items"]) == 2


def test_model_cannot_join_a_search_from_an_unrelated_source(ask):
    other = "周岚与林越同行。"

    async def act(data):
        if not data["observations"]:
            return {"tool": "search"}
        if len(data["observations"]) == 1:
            wrong = next(i for i, q in data["evidence"].items() if q == other)
            return {"tool": "search", "source": wrong, "term": "林越"}
        return {"tool": "finish"}

    async def reflect(data):
        choices = [i for i, q in data["evidence"].items() if q in (FIRST, SECOND)]
        assert len(choices) == 2
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in choices]}

    result = ask(
        FIRST + "\n" + other + GAP + SECOND,
        model=WorkflowStub(act=act, reflect=reflect, steps=3),
    )
    assert result["status"] == "INSUFFICIENT" and result["fallback"] is None
