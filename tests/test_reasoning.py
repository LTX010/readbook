"""End-to-end reasoning checks on stories outside both semantic suites."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.storage import Store
from tests.agent.workflow import WorkflowStub


@pytest.fixture
def ask(tmp_path):
    db = Store(tmp_path, "rules")

    def run(text, term, question, *, model=None, cursor=None):
        key = db.add("story.txt", text.encode())["id"]
        state = db.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
        a = text.index(term)
        span = Span(a, a + len(term))
        return asyncio.run(ReadingAgent(db, model).run(key, state["revision"], span, question))

    try:
        yield run
    finally:
        db.db.close()


def quotes(result):
    return [item["text"] for item in result["items"]]


TRANSFER = "时雨把木牌交给谁，对方又转交给谁？"
FIRST = "时雨把木牌交给程安。"
SECOND = "程安把木牌转交给周巧。"


@pytest.mark.parametrize(
    "other",
    [
        "程安把信封转交给周巧。",
        "周巧把木牌转交给程安。",
        "程安没有把木牌转交给周巧。",
        "据说程安把木牌转交给周巧。",
    ],
)
def test_chain_requires_same_item_direction_and_assertion(ask, other):
    result = ask(FIRST + "\n" + other, "时雨", TRANSFER)
    assert result["status"] == "INSUFFICIENT"
    assert not quotes(result)


def test_chain_uses_only_the_requested_delivery_in_order(ask):
    assert not quotes(ask(SECOND + "\n" + FIRST, "时雨", TRANSFER))
    noise = "时雨把皮箱交给季云。\n季云把皮箱送给阿海。\n" * 40
    text = "时雨在家。\n" + noise + FIRST + "\n" + noise + SECOND + "\n" + noise
    result = ask(text, "时雨", TRANSFER)
    assert quotes(result) == [FIRST, SECOND]
    assert not quotes(ask(text, "时雨", TRANSFER, cursor=text.index(SECOND)))


@pytest.mark.parametrize("omit", [True, False])
def test_valid_model_ids_cannot_hide_a_missing_link(ask, omit):
    actions = iter(
        [
            {"tool": "relations"},
            {"tool": "relations", "source": "E1", "term": "程安"},
            {"tool": "finish"},
        ]
    )

    async def act(data):
        return next(actions)

    async def reflect(data):
        ids = ["E2"] if omit else ["E1", "E2"]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

    model = WorkflowStub(act=act, reflect=reflect, steps=3)
    result = ask(FIRST + "\n" + SECOND, "时雨", TRANSFER, model=model)
    assert result["engine"] == "model" and result["fallback"] is None
    assert quotes(result) == ([] if omit else [FIRST, SECOND])


def test_model_sees_the_wrong_object_and_can_abstain(ask):
    async def reflect(data):
        assert data["evidence"] == {"E1": FIRST} and "行李" not in FIRST
        return {"status": "INSUFFICIENT"}

    result = ask(FIRST, "时雨", "时雨把行李交给谁？", model=WorkflowStub(reflect=reflect))
    assert result["engine"] == "model" and not quotes(result)


def test_third_lookup_follows_alias_in_previous_observation(ask):
    lines = ["何琳救下沈平。", "沈平说：“我现在用的名字是北海。”", "北海守着仓库。"]
    text = ("\n" + "天色暗了。\n" * 150).join(lines)
    q = "何琳救下的人以什么名字守着仓库？"
    result = ask(text, "何琳", q)
    assert quotes(result) == lines
    first, second, third = result["steps"]
    assert second["source"] in first["ids"]
    assert third["source"] in second["ids"]
    assert len({eid for step in result["steps"] for eid in step["ids"]}) <= 8
    for wrong in ["北海没有守着仓库。", "北海守着水井。", "听说北海守着仓库。"]:
        assert not quotes(ask(text.replace(lines[-1], wrong), "何琳", q))
    assert not quotes(ask(text, "何琳", q, cursor=text.index(lines[-1])))
    other = text.replace(lines[1], "沈平说林东的名字是北海。")
    assert not quotes(ask(other, "何琳", q))


def test_time_and_instructions_need_three_linked_quotes(ask):
    q = "乔松帮助的人几点收到通知，通知有什么要求？"
    lines = ["乔松帮助岳兰。", "下午两点，岳兰收到了通知。", "通知要求提前集合。"]
    assert quotes(ask("\n".join(lines), "乔松", q)) == lines
    assert not quotes(ask("\n".join(lines[:2]), "乔松", q))
    assert not quotes(ask("\n".join(lines).replace("岳兰收到", "林峰收到"), "乔松", q))


@pytest.mark.parametrize(
    "term,q,wrong,right",
    [
        ("陈平", "陈平的笔名是什么？", "陈平说林涛的笔名是南山。", "陈平的笔名是东海。"),
        ("渡船", "渡船用什么支付费用？", "渡船收取费用。", "渡船以“银票”充当费用。"),
        (
            "木桥",
            "进入木桥用什么支付费用？",
            "进入木桥需要缴纳费用。",
            "进入木桥需要用铜币支付费用。",
        ),
        ("夜航", "夜航的票款分了几笔支付？", "夜航票款已经支付三百元。", "夜航票款分了两笔支付。"),
        ("小路", "小路位于山的哪个方向？", "小路就在山下。", "小路在山的东南方向。"),
        (
            "肖同",
            "肖同说最早的照片摄于哪年？",
            "肖同说最早的一张摄于",
            "肖同说最早的照片摄于一九六五年。",
        ),
        (
            "徐雁",
            "徐雁有找到足以证明原因的物证吗？",
            "徐雁怀疑大火是人为引起的。",
            "徐雁找到了证明起因的物证。",
        ),
    ],
)
def test_fact_type_is_required(ask, term, q, wrong, right):
    assert not quotes(ask(wrong, term, q))
    assert quotes(ask(wrong + "\n" + right, term, q)) == [right]


def test_bid_amount_not_confused_with_total_cash(ask):
    q = "竞拍古琴时，黎东开价多少？"
    answer = "“六百元。”"
    source = "为古琴喊价的人正是黎东，他手头还有八千元。"
    assert not quotes(ask(source, "古琴", q))
    assert quotes(ask(answer + "\n" + source, "古琴", q)) == [answer, source]
    assert not quotes(ask(answer + "\n第三章 开幕\n" + source, "古琴", q))


def test_comparing_dates_needs_two_named_sources(ask):
    q = "收据上的日期比合约的期限早几天？"
    a = "收据上写的是九月十日。"
    b = "合约期限是九月十二日。"
    assert not quotes(ask(a + "\n便条日期是九月十一日。", "收据", q))
    assert quotes(ask(a + "\n" + b, "收据", q)) == [a, b]


def test_two_sided_answer_requires_model_to_select_both(ask):
    q = "蓝鲸的真名叫什么？"
    lines = ["“蓝鲸的真名叫什么？”", "“他叫做许宁。”"]
    text = "\n".join(lines)
    assert quotes(ask(text, "蓝鲸", q)) == lines

    async def reflect(data):
        return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    result = ask(text, "蓝鲸", q, model=WorkflowStub(reflect=reflect))
    assert result["status"] == "INSUFFICIENT"


def test_transfer_does_not_mix_two_deliveries_in_one_passage(ask):
    text = FIRST + "时雨把药包交给季云。\n季云把木牌转交给阿海。"
    assert not quotes(ask(text, "时雨", TRANSFER))
    assert not quotes(ask(FIRST + "\n程安把药包送给季云。", "时雨", "时雨交给谁，对方又送给谁？"))


def test_item_name_may_omit_a_possessor_but_not_change_the_object(ask):
    text = "时雨把库房的备用钥匙交给程安。"
    assert quotes(ask(text, "时雨", "时雨把备用钥匙交给谁？")) == [text]
    assert not quotes(ask(text, "时雨", "时雨把钥匙交给谁？"))


def test_question_can_omit_color_but_handoffs_cannot_change_it(ask):
    q = TRANSFER.replace("木牌", "牌")
    start = FIRST.replace("木牌", "白牌")
    end = SECOND.replace("木牌", "白牌")
    assert quotes(ask(start + "\n" + end, "时雨", q)) == [start, end]
    assert not quotes(ask(start + "\n" + end.replace("白牌", "黑牌"), "时雨", q))


def test_same_subject_required_for_both_timestamps(ask):
    q = "从暂停到恢复运行相隔几分钟？"
    first = "缆车于11:03暂停运行。"
    last = "轮渡于11:30恢复运行。"
    assert not quotes(ask(first + "\n" + last, "缆车", q))
    last = last.replace("轮渡", "缆车")
    assert quotes(ask(first + "\n" + last, "缆车", q)) == [first, last]


def test_legend_requires_the_reported_event(ask):
    q = "传说中海鹰击败过哪位选手？"
    intro = "旧报纸上有关于海鹰的传说。"
    for wrong in ["他没有击败过任何选手。", "他或许击败过一位选手。", "他击败过一支球队。"]:
        assert not quotes(ask(intro + "\n" + wrong, "海鹰", q))
    fact = "他击败过选手陈成。"
    assert quotes(ask(intro + "\n" + fact, "海鹰", q)) == [intro, fact]


def test_third_lookup_after_rollback_does_not_reuse_later_action(tmp_path):
    db = Store(tmp_path, "rules")
    agent = ReadingAgent(db)
    last = "北海守着仓库。"
    text = "何琳救下沈平。\n沈平说：“我现在用的名字是北海。”\n" + last
    q = "何琳救下的人以什么名字守着仓库？"
    try:
        key = db.add("story.txt", text.encode())["id"]
        for previous, cursor in enumerate([len(text), text.index(last), len(text)]):
            state = db.progress(key, Change(revision=previous, cursor=cursor, confirm=True))
            result = asyncio.run(agent.run(key, state["revision"], Span(0, 2), q))
            if cursor == len(text):
                assert quotes(result) == text.splitlines()
            else:
                assert result["status"] == "INSUFFICIENT" and not quotes(result)
    finally:
        db.db.close()


@pytest.mark.parametrize("omit", [True, False])
def test_model_must_select_intermediate_alias(ask, omit):
    lines = ["何琳救下沈平。", "沈平说：“我现在用的名字是北海。”", "北海守着仓库。"]
    q = "何琳救下的人以什么名字守着仓库？"

    async def act(data):
        steps = data["observations"]
        if not steps:
            return {"tool": "relations"}
        if len(steps) == 3:
            return {"tool": "finish"}
        source = next(i for i, line in data["evidence"].items() if line == lines[len(steps) - 1])
        return {"tool": "search", "source": source, "term": ["沈平", "北海"][len(steps) - 1]}

    async def reflect(data):
        items = [
            {"id": i, "kind": "QUOTE"}
            for i, line in data["evidence"].items()
            if not omit or line != lines[1]
        ]
        return {"status": "EVIDENCE", "items": items}

    model = WorkflowStub(act=act, reflect=reflect, steps=3)
    result = ask("\n".join(lines), "何琳", q, model=model)
    assert result["engine"] == "model"
    assert quotes(result) == ([] if omit else lines)
