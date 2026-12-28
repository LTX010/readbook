"""End-to-end offline queries on texts independent of the evaluation corpus."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.storage import Store
from tests.agent.workflow import WorkflowStub


@pytest.fixture
def ask(tmp_path):
    store = Store(tmp_path, "rules")

    def run(text, term, question, *, cursor=None, model=None):
        key = store.add("story.txt", text.encode())["id"]
        start = text.index(term)
        anchor = Span(start, start + len(term))
        store.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
        return asyncio.run(ReadingAgent(store, model).run(key, 1, anchor, question))

    try:
        yield run
    finally:
        store.db.close()


@pytest.mark.parametrize(
    "term,question,distractor,support",
    [
        ("名册", "名册有多少页？", "桌上摊着三本名册。", "名册共有四十二页。"),
        ("白帆", "白帆敲了几次门？", "白帆买了五张票。", "白帆敲了两次门。"),
        ("方宁", "方宁为什么赶路？", "方宁在雨中赶路。", "方宁赶路是为了赴约。"),
        ("木箱", "木箱是谁制作的？", "赵刚搬走了木箱。", "木箱是由木匠制作的。"),
        ("守卫", "守卫自称什么身份？", "守卫翻开了册子。", "守卫自称向导。"),
        ("齐原", "齐原说了什么？", "朋友说：“齐原过来了。”", "齐原说：“先别出门。”"),
        ("花盆", "花盆是什么颜色？", "花盆摔碎了。", "花盆是淡黄色的。"),
        ("石青", "石青的住址是什么？", "石青正在吃饭。", "石青的住址是石桥巷五号。"),
    ],
)
def test_require_question_specific_evidence(ask, term, question, distractor, support):
    text = distractor + "\n" + support
    early = ask(text, term, question, cursor=len(distractor))
    assert early["status"] == "INSUFFICIENT" and early["items"] == []
    result = ask(text, term, question)
    assert result["status"] == "RAW_ONLY"
    assert [i["text"] for i in result["items"]] == [support]


def test_distinguish_attributions_and_do_not_repeat_quotes(ask):
    guess = "管家说：“我猜这幅画是学徒画的。”"
    claim = "秦山说：“这幅画是我画的。”"
    text = f"{guess}\n秦山收起这幅画。\n{claim}\n{claim}"
    result = ask(text, "这幅画", "这幅画是谁画的？")
    assert [(i["text"], i["kind"]) for i in result["items"]] == [
        (guess, "GUESS"),
        (claim, "SELF_REPORT"),
    ]


def test_offline_fallback_uses_same_evidence_gate(ask):
    async def timeout(data):
        raise TimeoutError

    result = ask(
        "三个人都去看了戏。",
        "戏",
        "戏演了几场？",
        model=WorkflowStub(reflect=timeout),
    )
    assert result["fallback"] == "timeout"
    assert result["engine"] == "rules" and result["status"] == "INSUFFICIENT"


def test_unknown_attribute_and_unrelated_number(ask):
    text = "墙角有一只旧竹篮。\n布袋里放着十个苹果。"
    assert ask(text, "竹篮", "竹篮里有几个苹果？")["items"] == []
    assert ask(text, "竹篮", "竹篮的售价是多少？")["items"] == []


@pytest.mark.parametrize(
    "term,question,distractor",
    [
        ("秦川", "两个秦川是同事吗？", "两个人都叫秦川，连笔迹也很像。"),
        ("梅洛", "梅洛出海了几次？", "梅洛去了三次医院。"),
        ("梅洛", "梅洛为什么出海？", "梅洛因为下雨而迟到。"),
        ("画册", "画册是谁画的？", "画册没有署名。\n我猜那张地图是阿远画的。"),
        ("店主", "店主说了什么？", "店主说了什么？"),
        ("手杖", "手杖是什么颜色？", "手杖是金属做的。"),
        ("房契", "房契在哪里？", "房契不见了。"),
    ],
)
def test_reject_incidental_matches(ask, term, question, distractor):
    assert ask(distractor, term, question)["status"] == "INSUFFICIENT"


def test_comparison_needs_both_accounts(ask):
    one = "车票写着列车八点到站。"
    two = "时刻表上列车九点到站。"
    q = "车票和时刻表上列车到站时间一致吗？"
    assert ask(one, "列车", q)["items"] == []
    result = ask(one + "\n" + two, "列车", q)
    assert [i["text"] for i in result["items"]] == [one, two]


def test_number_belongs_to_another_sentence(ask):
    text = "讲义封面已经破损。附录还有十八页。"
    assert ask(text, "讲义", "讲义有几页？")["status"] == "INSUFFICIENT"


def test_multiple_statements_keep_dialogue_and_remove_duplicates(ask):
    first = "苏远说：“灯熄了吗？”"
    second = "苏远说：“拿根蜡烛来。”"
    result = ask(f"{first}\n苏远回过头。\n{second}\n{first}", "苏远", "苏远都说了什么？")
    assert [i["text"] for i in result["items"]] == [first, second]


def test_time_comparison_follows_a_cited_object(ask):
    reading = "登山队长的怀表停在了06:12。"
    report = "方圆说：“听说怀表停在山顶升旗的那一刻。”"
    record = "值班簿记载山顶升旗在六点二十。"
    question = "方圆关于怀表停走时间的说法和值班簿记载的升旗时间一致吗？"
    text = reading + "\n" + "雪落在山路上。\n" * 200 + report + "\n" + record
    result = ask(text, "方圆", question)
    assert [i["text"] for i in result["items"]] == [reading, report, record]
    assert [i["kind"] for i in result["items"]] == ["QUOTE", "REPORTED", "QUOTE"]
    # The initial search already finds all three records. A complete group
    # must not trigger another lookup.
    assert len(result["steps"]) == 1
    first = result["steps"][0]
    assert first["tool"] == "search" and not first["source"] and len(first["ids"]) >= 3
    # Moving the cutoff into the last quote removes the comparison.
    assert ask(text, "方圆", question, cursor=len(text) - 2)["status"] == "INSUFFICIENT"


@pytest.mark.parametrize(
    "reading,record",
    [
        ("清洁工在六点到岗。", "日志记载大桥通车时间为八点。"),
        ("挂钟指着六点。", "日志记载隧道开工时间为八点。"),
        ("挂钟指着六点。", "日报记载大桥通车时间为八点。"),
        ("挂钟指着六点。", "日志记载大桥通车的盛况。"),
        ("挂钟旁的客人七点离开。", "日志记载大桥通车时间为八点。"),
    ],
)
def test_unrelated_times_cannot_complete_a_comparison(ask, reading, record):
    report = "徐安说：“听说挂钟停在大桥通车的那一刻。”"
    text = f"{reading}\n{report}\n{record}"
    q = "徐安的挂钟停走时刻和日志记载的大桥通车时间相符吗？"
    assert ask(text, "徐安", q)["items"] == []


def test_two_observations_from_one_source_do_not_count_as_two_sources(ask):
    text = "车票上写着列车八点到站。\n另一张车票上写着列车九点到站。"
    q = "车票和时刻表上列车到站时间一致吗？"
    assert ask(text, "列车", q)["items"] == []


def test_time_comparison_matches_event_not_just_the_name(ask):
    first = "车票写着列车八点到站。"
    other = "时刻表上列车七点发车。"
    last = "时刻表上列车八点到站。"
    q = "车票和时刻表上列车到站时间一致吗？"
    assert ask(f"{first}\n{other}", "列车", q)["items"] == []
    for term in ("车票", "时刻表", "列车"):
        result = ask(f"{first}\n{other}\n{last}", term, q)
        assert [item["text"] for item in result["items"]] == [first, last]


@pytest.mark.parametrize("use_model", [False, True])
def test_departure_does_not_establish_arrival(ask, use_model):
    async def reflect(data):
        return {
            "status": "EVIDENCE",
            "items": [{"id": eid, "kind": "QUOTE"} for eid in data["evidence"]],
        }

    model = WorkflowStub(reflect=reflect) if use_model else None
    result = ask(
        "车票写着列车八点发车。\n时刻表上列车九点到站。",
        "列车",
        "车票和时刻表上列车到站时间一致吗？",
        model=model,
    )
    assert result["engine"] == ("model" if use_model else "rules")
    assert result["status"] == "INSUFFICIENT" and not result["items"]


def test_time_event_before_conjunction(ask):
    first = "库管在八点寄出蓝色包裹。"
    second = "邮局记录显示蓝色包裹于九点寄出。"
    question = "包裹的寄出时间和邮局记录相符吗？"
    result = ask(first + "\n" + second, "蓝色包裹", question)
    assert [q["text"] for q in result["items"]] == [first, second]
    wrong = first.replace("寄出", "收到")
    assert ask(wrong + "\n" + second, "蓝色包裹", question)["items"] == []


def test_custom_attribution_requires_the_action(ask):
    text = "石像放在院中，旁边是赵先生。"
    q = "石像是谁雕刻的？"
    assert ask(text, "石像", q)["items"] == []
    supporting = "石像是石匠雕刻的。"
    result = ask(text + "\n" + supporting, "石像", q)
    assert [item["text"] for item in result["items"]] == [supporting]


def test_repeated_reading_uses_latest_observation(ask):
    earlier = "大厅里的座钟显示三点。"
    reading = "临走前，座钟仍旧显示三点。"
    report = "老张说：“听说座钟停在广场升旗的那一刻。”"
    record = "值班簿记载广场升旗在四点。"
    question = "老张对座钟停走时间的说法和值班簿记载的升旗时间一致吗？"
    text = f"{earlier}\n{reading}\n{report}\n{record}"
    result = ask(text, "老张", question)
    assert [item["text"] for item in result["items"]] == [reading, report, record]
