"""Evidence sufficiency checks with independent stories and moving read boundaries."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.storage import Store
from tests.agent.workflow import WorkflowStub


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path, "local")
    try:
        yield db
    finally:
        db.db.close()


def ask(store, book, term, question, cursor, model=None):
    key = book["id"]
    revision = store.meta(key)["revision"]
    new = store.progress(key, Change(cursor=cursor, revision=revision, confirm=True))
    pos = store.index(key).text.index(term)
    agent = ReadingAgent(store, model)
    return asyncio.run(agent.run(key, new["revision"], Span(pos, pos + len(term)), question))


@pytest.mark.parametrize(
    "term, question, distractor, evidence",
    [
        ("海报", "海报是由谁印制的？", "韩青捡起海报。林乔印制了传单。", "海报由许冬印制。"),
        ("新书", "新书是谁印的？", "新书上印了三朵小花。", "秦师傅印了这本新书。"),
        ("红伞", "红伞是谁制作的？", "红伞不是林安制作的。", "红伞是何师傅制作的。"),
        ("围巾", "围巾是谁缝的？", "云舒把围巾交给乔安。", "围巾是梅姨亲手缝的。"),
        ("车票", "车票一共多少钱？", "车票一共发了三张。", "车票每张十元。"),
        ("日记", "日记共有几页？", "日记翻到第十二页，夹着三张车票。", "日记一共三十页。"),
        ("铜铃", "铜铃响了几次？", "“铜铃响了两次吗？”", "铜铃响了三次。"),
        ("警报", "警报响了多少次？", "警报响起，守卫敲了三次门。", "警报连续响了两次。"),
        ("许宁", "许宁为何离开？", "许宁离开了。小齐因为下雨没走。", "许宁为了找人离开了。"),
        ("地图", "地图的副本藏在哪里？", "地图放在了桌子上。", "地图的副本藏在柜子里。"),
        ("檀木", "檀木在哪儿？", "檀木现在还没有找到。", "檀木放在东厢房。"),
        ("阿夏", "阿夏和阿秋是姐妹吗？", "阿夏和阿秋长得像姐妹。", "阿夏和阿秋是亲姐妹。"),
        ("林安", "林安和小雨是姐妹吗？", "林安和小雪是姐妹。", "林安和小雨是亲姐妹。"),
        ("水泵", "水泵的故障查清了吗？", "水泵的故障未能查清。", "水泵的故障已查清，是短路所致。"),
        (
            "电梯",
            "电梯的故障是否已经查明？",
            "电梯停了，故障原因不详。",
            "电梯的故障已查明，线路断裂。",
        ),
        ("唐书", "唐书自称什么身份？", "唐书给水手送了水果。", "唐书自称领航员。"),
        ("宋小鱼", "宋小鱼是谁？", "宋小鱼走了。", "宋小鱼是客栈的掌柜。"),
        (
            "大钟",
            "大钟的机械故障查明了吗？",
            "大钟突然发生故障。",
            "大钟的机械故障已经确认，齿轮断裂。",
        ),
        (
            "小乔",
            "关于相机的来源，小乔说了什么？",
            "小乔说：“我爱喝茶。”",
            "小乔说：“相机是租来的。”",
        ),
        ("安明", "安明说自己去过几次？", "安明说：“我有三张票。”", "安明说：“我去过两次。”"),
        ("周夏", "周夏为什么帮助林舟？", "周夏帮助林舟。", "周夏为了报恩帮助林舟。"),
    ],
)
def test_abstain_until_matching_evidence_then_rollback(store, term, question, distractor, evidence):
    prefix = distractor + "\n"
    text = prefix + evidence
    book = store.add("pair.txt", text.encode())
    for cursor in (len(prefix), len(text), len(prefix)):
        result = ask(store, book, term, question, cursor)
        if cursor == len(text):
            assert result["status"] == "RAW_ONLY"
            assert [q["text"] for q in result["items"]] == [evidence]
        else:
            assert result["status"] == "INSUFFICIENT"
            assert not result["items"]


def test_position_of_first_appearance_cannot_explain_it(store):
    text = "园丁坐在鱼池旁。"
    book = store.add("garden.txt", text.encode())
    result = ask(store, book, "园丁", "园丁首次露面是为什么？", len(text))
    assert result["status"] == "INSUFFICIENT" and not result["items"]


@pytest.mark.parametrize("failure", [False, True])
def test_valid_id_is_not_enough_even_after_fallback(store, failure):
    text = "秦平把请柬递给客人。"
    book = store.add("test.txt", text.encode())

    async def reflect(data):
        assert data["evidence"] == {"E1": text}
        if failure:
            raise TimeoutError
        return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    async def analyze(data):
        return {"support": [[]]}  # The invitation changes hands, its printer is unknown.

    model = WorkflowStub(reflect=reflect)
    model.analyze = analyze
    result = ask(store, book, "请柬", "是谁印的请柬？", len(text), model)
    assert result["fallback"] == ("timeout" if failure else None)
    assert result["engine"] == ("rules" if failure else "model")
    assert result["status"] == "INSUFFICIENT" and not result["items"]


def test_model_cannot_use_a_followup_as_evidence_without_the_link(store):
    text = "小满走进院子。\n程溪把信交给小满。"
    book = store.add("letter.txt", text.encode())
    actions = iter(
        [
            {"tool": "relations"},
            {"tool": "first", "source": "E1", "term": "小满"},
            {"tool": "finish"},
        ]
    )

    async def act(data):
        return next(actions)

    async def reflect(data):
        assert data["evidence"]["E2"] == "小满走进院子。"
        return {"status": "EVIDENCE", "items": [{"id": "E2", "kind": "QUOTE"}]}

    model = WorkflowStub(act=act, reflect=reflect, steps=3)
    result = ask(store, book, "程溪", "收信人之前在哪里出现过？", len(text), model)
    assert result["engine"] == "model" and result["fallback"] is None
    assert result["status"] == "INSUFFICIENT" and not result["items"]


def test_comparison_needs_two_readings_and_a_source(store):
    clock = "怀表的指针停在了八点。"
    speaker = "小齐说：“听说怀表停下时船刚开。”"
    record = "航海日志上写着九点开船。"
    question = "小齐的说法有何来源，和航海日志上的时间一致吗？"
    prefix = clock + "\n" + "海面起雾了。\n" * 150 + "酒馆五点开门。\n" + speaker + "\n"
    text = prefix + record
    book = store.add("boat.txt", text.encode())
    early = ask(store, book, "小齐", question, len(prefix))
    assert early["status"] == "INSUFFICIENT" and early["items"] == []
    full = ask(store, book, "小齐", question, len(text))
    assert [item["text"] for item in full["items"]] == [clock, speaker, record]
    assert full["steps"][1]["source"] in full["steps"][0]["ids"]
