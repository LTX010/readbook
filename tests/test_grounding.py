"""End-to-end P0 coverage using independent documents, including invalid model subsets."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.agent import ReadingAgent, ReadingTools, Span
from backend.main import Change
from backend.storage import Store


@pytest.fixture
def ask(tmp_path):
    store = Store(tmp_path, "test")

    def run(lines, term, question, picks=None, cursor=None):
        text = "\n".join(lines)
        key = store.add("archive.txt", text.encode())["id"]
        revision = store.progress(
            key,
            Change(revision=0, cursor=cursor if cursor is not None else len(text), confirm=True),
        )["revision"]
        anchor = None
        if term:
            start = text.index(term)
            anchor = Span(start, start + len(term))
        model = None
        if picks is not None:

            async def choose(payload):
                if picks == "timeout":
                    raise TimeoutError
                index = {quote: eid for eid, quote in payload["evidence"].items()}
                return {
                    "status": "EVIDENCE",
                    "items": [{"id": index[lines[i]], "kind": "QUOTE"} for i in picks],
                }

            model = SimpleNamespace(ready=True, choose=choose)
        response = asyncio.run(ReadingAgent(store, model).run(key, revision, anchor, question))
        if picks == "timeout":
            assert response["fallback"] == "timeout"
        elif picks is not None:
            assert response["engine"] == "model" and not response["fallback"]
        for q in response["items"]:
            assert text[q["start"] : q["end"]] == q["text"]
            assert q["end"] <= response["cursor"]
        if not response["items"]:
            assert response["status"] == "INSUFFICIENT"
        return [i["text"] for i in response["items"]]

    yield run
    store.db.close()


PAIRS = [
    ("它", "吴清用的“它”是指什么？", ["方文把银尺递给吴清。", "吴清用它量了一下桌子的宽度。"]),
    ("它们", "被命名晨光的“它们”是什么？", ["林清把花苗交给江源。", "江源给它们取名为晨光。"]),
    (
        "姨母",
        "那个拿出相片的“她”是谁？",
        ["杜梅是罗森的姨母。", "罗森喊了一声姨母，她拿出一张相片。"],
    ),
    (
        "林夏",
        "林夏门下的姐弟如何分工？",
        ["林夏有两个徒弟，姐姐叫纪芳，弟弟叫纪松。", "纪松负责收信，纪芳负责校对。"],
    ),
    (
        "他",
        "码头没有上船的“他”是纪芳还是纪松？",
        ["姐姐叫纪芳，弟弟叫纪松。", "姐姐在码头等弟弟。他到了却没上船。"],
    ),
    (
        "大山",
        "送信的大山是哪位队员，负责什么工作？",
        ["邱宏是通讯员，队员们管他叫大山。", "大山清晨送出第一封信。"],
    ),
    (
        "赵明",
        "赵明的学生怀疑哪件东西发出噪音？",
        ["邹宁是赵明的学生。", "邹宁怀疑机房的噪音来自旧风扇。"],
    ),
    (
        "宋倩",
        "宋倩的舅舅欠了什么钱，谁替他还的？",
        ["陆宇是宋倩的舅舅。", "杨帆替陆宇还清了欠下的房钱。"],
    ),
    (
        "紫箱",
        "箱子上写了什么，里面装哪些东西？",
        ["紫箱上写着访客登记。", "紫箱里面装着一本名册。"],
    ),
    (
        "出发",
        "改期前后分别在哪一天几点出发？",
        ["通知写着周一八点出发。", "站长把出发从周一改到周三，钟点照旧。"],
    ),
    (
        "齐雨",
        "按前后两段推算，齐雨抵达码头时是几点？",
        ["上午九点，船驶入了河口。", "半个小时后，齐雨抵达码头。"],
    ),
    ("陈星", "陈星的老师把蓝笔给了谁？", ["许安是陈星的老师。", "许安把蓝笔送给了唐笑。"]),
    ("陶青", "陶青是园丁的哪位亲属？", ["村里只有园丁程勇和木匠还在忙。", "陶青是程勇的母亲。"]),
    (
        "明信片",
        "明信片的收件人给冬雨递了什么？",
        ["程辉把明信片寄给乔蓝。", "乔蓝在门前把一本杂志递给冬雨。"],
    ),
    (
        "毛衣",
        "何阳的猜测和周月实际放毛衣的地点分别是哪里？",
        ["周月把毛衣放在抽屉里。", "何阳猜测毛衣还在箱子里。"],
    ),
    ("津贴", "津贴分给哪两位？", ["两位值班员分别是张原和白谷。", "这笔津贴分给两位值班员。"]),
    (
        "黑竹",
        "章北称为黑竹的那位船工全名叫什么？",
        ["章北管新来的船工叫黑竹。", "新来的船工全名杨宁。"],
    ),
    (
        "练习",
        "领队承认的歌声是在演出前多久唱的？",
        ["领队说：“我唱歌声很小，是练习那天。”", "练习比演出早了三天。"],
    ),
]


@pytest.mark.parametrize("term,question,lines", PAIRS)
def test_require_complete_path_even_if_the_model_drops_one_end(ask, term, question, lines):
    assert ask(lines, term, question) == lines
    assert ask(lines, term, question, [1, 0]) == lines
    assert not ask(lines, term, question, [0])
    assert not ask(lines, term, question, [1])


@pytest.mark.parametrize(
    "term,question,lines",
    [
        (
            "海宁",
            "海宁的师父从信封里发现了什么，卡片背面还有什么？",
            ["海宁的师父是柏川。", "柏川从信封里抽出一张卡片。", "卡片背面贴着一枚树叶。"],
        ),
        (
            "海星",
            "从海星发信到本人接回音相隔多久？",
            [
                "何飞是记录员，同事管他叫海星。",
                "海星在10:31发出第一封信。",
                "十一点，何飞接到了回音。",
            ],
        ),
        (
            "姐姐",
            "姐姐修改过什么，后来稿件到了哪位编辑手中？",
            [
                "姐姐叫施羽，妹妹叫施雪。",
                "施羽在稿件上修改了两处标点。",
                "施羽把稿件交给编辑方亮。",
            ],
        ),
        (
            "春潮",
            "笔名春潮和用春潮署名的分别是谁？",
            [
                "秋泉说：“我常用春潮这个名字。”",
                "有人寄来一封诗稿，署名是春潮。",
                "真正寄出诗稿的人是吴希，署名是她借用的。",
            ],
        ),
    ],
)
def test_no_partial_three_part_proof(ask, term, question, lines):
    assert ask(lines, term, question) == lines
    assert ask(lines, term, question, [2, 0, 1]) == lines
    for i in range(3):
        assert not ask(lines, term, question, [j for j in range(3) if i != j])


@pytest.mark.parametrize(
    "extra",
    [
        "乔蓝用它量了一下。",
        "听说吴清用它量了一下。",
        "吴清没用它。",
        "吴清用它测量了吗？",
        "吴清接过另一把尺。\n吴清用它量了一下。",
        "第二章 休息\n吴清用它量了一下。",
    ],
)
def test_pronoun_needs_an_unambiguous_recipient_and_unbroken_context(ask, extra):
    assert not ask(["方文把银尺递给吴清。", extra], "它", "吴清用的“它”是指什么？")


def test_same_model_path_cannot_hide_alternative_role_assignment(ask):
    lines = ["邹宁是赵明的学生。", "梁秋是赵明的学生。", "邹宁怀疑噪音来自旧风扇。"]
    question = "赵明的学生怀疑哪件东西发出噪音？"
    assert not ask(lines, "赵明", question)
    assert not ask(lines, "赵明", question, [0, 2])


@pytest.mark.parametrize(
    "question,term,fact",
    [
        ("陈星的老师把笔借给谁？", "陈星", "许安是陈星的老师。\n许安把笔寄给江兰。"),
        ("书包在哪里？", "书包", "方明猜测书包在房间里。"),
        ("书包在哪里？", "书包", "书包不在房间里。"),
        ("韩枫在销量榜上排第几？", "韩枫", "韩枫在销量榜上出现过两次。"),
        ("赵明在销量榜上排第几？", "赵明", "赵明在风云榜排名第三。"),
        ("林青和站长是同一个何远吗？", "林青", "何远的化名是林青。"),
        ("郑彬的老师把画册给了谁？", "郑彬", "何阳把画册交给吕霜。\n郑彬的老师是顾春。"),
        ("月季的花期是几天？", None, "工匠在三天前浇过一次水。"),
        ("礼金分给哪两位？", "礼金", "礼金分给两位销售员。"),
        (
            "按前后两段推算，陆红到达时是几点？",
            "陆红",
            "有人说早上九点。\n第二章 夜雨\n半小时后，陆红到达。",
        ),
    ],
)
def test_loosely_related_candidate_never_counts_as_proof(ask, monkeypatch, question, term, fact):
    lines = fact.splitlines()

    def fake_search(tools, *args, **kwargs):
        return [(tools.prefix.text.index(q), tools.prefix.text.index(q) + len(q)) for q in lines]

    monkeypatch.setattr(ReadingTools, "search", fake_search)
    for model in (None, list(range(len(lines))), "timeout"):
        assert not ask(lines, term, question, model)


def test_rewind_and_unread_replacement_do_not_complete_a_chain(ask):
    intro = "乔舟是秦涵的老师。"
    lines = [intro, "乔舟把地图送给程云。"]
    q = "秦涵的老师把地图给了谁？"
    for suffix in [lines[1], "乔舟在家休息。"]:
        assert not ask([intro, suffix], "秦涵", q, cursor=len(intro) + 1)
    assert ask(lines, "秦涵", q, "timeout") == lines


@pytest.mark.parametrize(
    "question", ["木盒是什么颜色，放在哪里？", "木盒是什么颜色，里面装着什么？"]
)
def test_two_attributes_require_the_same_object(ask, question):
    color = "木盒是蓝色的。"
    other = "放在木架上。" if "哪里" in question else "里面装着印泥。"
    for start in ("木盒", "它"):
        lines = [color, start + other]
        assert ask(lines, "木盒", question) == lines
        assert ask(lines, "木盒", question, [1, 0]) == lines
        assert not ask(lines, "木盒", question, [0])
        assert not ask(lines, "木盒", question, [1])
    for mismatch in [
        "铜盒" + other,
        "听说木盒" + other,
        "木盒可能" + other,
        "后来取出铜盒。\n它" + other,
    ]:
        assert not ask([color, mismatch], "木盒", question)


def test_an_immediate_explanation_preserves_the_referent(ask):
    parts = ["商人拿出一个木盒。", "它放在书桌上。"]
    for term in ["木盒", None]:
        assert ask(parts, term, "木盒放在哪里？") == parts
        assert not ask(parts, term, "木盒放在哪里？", [1])
    assert not ask(["商人拿出一个木盒和两本书。", parts[1]], "木盒", "木盒放在哪里？")


def test_nonlocal_negation_and_mismatched_person_do_not_cancel_each_other(ask):
    q = "孙东过去的老师把名单给了谁？"
    facts = ["陈成曾经教孙东绘画，两人后来去了不同的城市。", "陈成把名单赠给王二。"]
    assert ask(facts, "孙东", q) == facts
    assert not ask([facts[0].replace("曾经", "没有"), facts[1]], "孙东", q)


def test_two_unrelated_deliveries_cannot_be_joined(ask):
    q = "包裹的收件人给夏天递了什么？"
    lines = ["商宁把包裹寄给方木。", "李明把包裹交给王安。", "王安把一本杂志递给夏天。"]
    assert not ask(lines, "包裹", q)
    assert not ask(lines, "包裹", q, [1, 2])
    lines[1] = "方木把包裹交给王安。"
    assert ask(lines, "包裹", q) == lines[1:]


def test_context_and_claim_for_two_versions(ask):
    q = "张凯将信藏在哪里，传闻中寄到老家的又是哪一版？"
    lines = ["张凯拿出家信，将信藏在夹层里。", "据说家信的复印件寄到了老家。"]
    assert ask(lines, "家信", q) == lines
    assert not ask(lines, "家信", q, [0])
    assert not ask([lines[0], lines[1].replace("老家", "单位")], "家信", q)


def test_unrelated_speaker_or_subject_cannot_supply_the_missing_rank(ask, monkeypatch):
    question = "旁人听说校长一年前就晋入了几级教员？"

    def nearest(tools, *args, **kwargs):
        return [(0, len(tools.prefix.text))]

    monkeypatch.setattr(ReadingTools, "search", nearest)
    assert not ask(["听说主任一年前就晋入了四级教员。"], None, question)


@pytest.mark.parametrize(
    "term,question,fact",
    [
        ("方宁", "方宁在荣誉榜上排第几？", "方宁说，宋思在荣誉榜上排第三。"),
        ("木盒", "木盒放在哪里？", "木盒旁的雨伞放在门口。"),
        ("木盒", "木盒是什么颜色？", "木盒里的丝巾是红色的。"),
        ("木盒", "木盒放在哪里？", "木盒是蓝色的，另有一把折扇。\n它放在柜子里。"),
    ],
)
def test_fact_in_the_same_paragraph_must_belong_to_the_right_subject(ask, term, question, fact):
    lines = fact.splitlines()
    assert not ask(lines, term, question)
    assert not ask(lines, term, question, list(range(len(lines))))


@pytest.mark.parametrize("fact", ["木盒在书房。", "木盒放在东厢房。", "木盒被放进抽屉。"])
def test_accept_explicit_location(ask, fact):
    assert ask([fact], "木盒", "木盒在哪里？") == [fact]


@pytest.mark.parametrize("term", [None, "飞云掌"])
@pytest.mark.parametrize(
    "line,valid",
    [
        ("飞云掌不能举起三百斤石头。", False),
        ("飞云掌不可能举起三百斤石头。", False),
        ("飞云掌只能防御，巨力术能举起三百斤石头。", False),
        ("巨力术能举起三百斤石头，飞云掌只能防御。", False),
        ("飞云掌练到大成也不能举起三百斤石头。", False),
        ("飞云掌练到大成，巨力术能举起三百斤石头。", False),
        ("飞云掌能举起三百斤石板。", False),
        ("听说飞云掌能举起三百斤石头。", False),
        ("飞云掌能举起三百斤石头。", True),
        ("飞云掌练到大成，能举起三百斤石头。", True),
        ("“飞云掌：练至大成，可举三百斤巨石。”", True),
    ],
)
def test_lifting_capacity_requires_an_affirmative_bound_predicate(ask, term, line, valid):
    question = "飞云掌练到大成能举起多重的石头？"
    for picks in (None, [0]):
        assert ask([line], term, question, picks) == ([line] if valid else [])


def test_capacity_distinguishes_a_name_from_a_negation_or_a_different_selection(ask):
    facts = ["不动掌能举起三百斤石头。"]
    for picks in (None, [0]):
        assert ask(facts, "不动掌", "不动掌能举起多重的石头？", picks) == facts
        assert not ask(facts, "不动掌", "飞云掌练到大成能举起多重的石头？", picks)


@pytest.mark.parametrize("term", [None, "木盒"])
@pytest.mark.parametrize(
    "line,valid",
    [
        ("木盒在三年前就已经被毁了。", False),
        ("木盒在午后失踪了。", False),
        ("木盒在昨天下午被人带走了。", False),
        ("木盒在2020年被烧毁。", False),
        ("木盒在下雨时失踪。", False),
        ("木盒在书房。", True),
        ("木盒放在三楼的柜子里。", True),
        ("木盒被放进抽屉。", True),
    ],
)
def test_temporal_context_is_not_a_storage_location(ask, term, line, valid):
    for picks in (None, [0]):
        assert ask([line], term, "木盒放在哪里？", picks) == ([line] if valid else [])


def test_temporal_context_cannot_complete_a_second_property(ask):
    lines = ["木盒是蓝色的。", "它在三年前就被毁了。"]
    for picks in (None, [0, 1]):
        assert not ask(lines, "木盒", "木盒是什么颜色，放在哪里？", picks)


@pytest.mark.parametrize(
    "question,fact,wrong",
    [
        ("江雪拜谁为师？", "江雪的师父是白城。", "白城是江雪的徒弟。"),
        (
            "哪位老师从张同手上接过书包？",
            "张同把书包交给了老师唐雪。",
            "张同把画册交给了老师唐雪。",
        ),
        (
            "谁寄东西给唐雪，寄的是什么？",
            "赵风把桌布寄给了老师唐雪。",
            "赵风把桌布借给了老师唐雪。",
        ),
    ],
)
def test_complete_literal_relation_can_support_changed_word_order(
    ask, monkeypatch, question, fact, wrong
):
    assert ask([fact], None, question) == [fact]

    def nearest(tools, *args, **kwargs):
        return [(0, len(tools.prefix.text))]

    monkeypatch.setattr(ReadingTools, "search", nearest)
    for model in (None, [0], "timeout"):
        assert ask([fact], None, question, model) == [fact]
        for unsupported in (wrong, "据说" + fact, "也许" + fact):
            assert not ask([unsupported], None, question, model)
