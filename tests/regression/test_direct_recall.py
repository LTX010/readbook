"""Long gaps, changed names and counterfactuals for selection-free retrieval."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.guardrails.budget import MAX_CHARS, MAX_QUOTES, MAX_STEPS
from backend.reading_agent.runtime.state import Session
from backend.storage import Store

CASES = [
    (
        "role_give",
        "请问，{a}的姐姐把{obj}寄给了谁？",
        ["{b}是{a}的姐姐。", "{b}把{obj}寄给了{c}。"],
        "{b}把蓝围巾寄给了{c}。",
    ),
    (
        "role_get",
        "{a}的助手把{obj}交给谁了？",
        ["{a}的助手是{b}。", "{b}把{obj}交给{c}。"],
        "{c}把{obj}交给了{b}。",
    ),
    (
        "past",
        "{a}以前的老师把{obj}给了谁？",
        ["{b}曾经教过{a}绘图。", "{b}把{obj}赠给了{c}。"],
        "听说{b}把{obj}赠给了{c}。",
    ),
    (
        "uncle",
        "{a}的舅舅怀疑什么在发出响声？",
        ["{b}是{a}的舅舅。", "{b}怀疑响声来自地下室。"],
        "{c}怀疑响声来自地下室。",
    ),
    (
        "twice",
        "{a}的老师的妹妹把海报递给了谁？",
        ["{a}的老师是{b}。", "{c}是{b}的妹妹。", "{c}把海报递给{d}。"],
        "{d}把海报递给{b}。",
    ),
    (
        "event",
        "{a}的师父从档案袋里发现了什么，照片背面还有什么？",
        ["{a}的师父是{b}。", "{b}从档案袋里取出一张照片。", "照片背面写着一道暗号。"],
        "明信片背面写着一道暗号。",
    ),
    (
        "alias",
        "给夜校授课的{nick}是谁的化名？",
        ["{a}的化名是{nick}。", "{nick}每周去夜校授课。"],
        "{c}每周去夜校授课。",
    ),
    (
        "alias_give",
        "{a}用化名把{obj}交给了谁？",
        ["{a}的化名是{nick}。", "{nick}把{obj}交给了{b}。"],
        "别名叫{b}的读者把{obj}交给了{c}。",
    ),
    (
        "time",
        "从进场到退场相隔几分钟？",
        ["巡演团进场时间为19:03。", "巡演团于19:27退场。"],
        "另一个代表队于19:27退场。",
    ),
    (
        "time_role",
        "从{nick}发信到本人收信相隔多久？",
        ["{a}是调查员，邻居管他叫{nick}。", "{nick}十点发出第一封信。", "{a}十一点收到了信。"],
        "{b}十一点收到了信。",
    ),
    ("rewrite", "{obj}被{a}借给了谁？", ["{a}把{obj}借给了{b}。"], "{a}把{obj}还给了{b}。"),
    (
        "active",
        "还记得{a}把哪样东西寄给了{b}吗？",
        ["{a}把{obj}寄给了{b}。"],
        "{a}把{obj}寄给了{c}。",
    ),
    (
        "transfer",
        "{a}送出的{obj}经谁转交到了{c}手里？",
        ["{a}把{obj}送给了{b}。", "{b}把{obj}转交给{c}。"],
        "{b}把旧钢笔转交给{c}。",
    ),
    ("place", "请问，{obj}现在放在哪里？", ["{obj}放在窗台上。"], "{obj}旁的果盘放在窗台上。"),
    ("tool", "{a}的老师曾经帮助过谁？", ["{b}是{a}的老师。", "{b}帮助过{c}。"], "{c}帮助过{b}。"),
    (
        "person",
        "{obj}的收件人给{d}递了什么？",
        ["{a}把{obj}寄给了{b}。", "{b}把一支铅笔递给{d}。"],
        "{c}把一支铅笔递给{d}。",
    ),
]
NAMES = [
    ("关策", "叶子丹", "池舟", "杜红", "木犀", "相机"),
    ("岳雯", "陈青枫", "柏欣", "刘琪", "海棠", "铜壶"),
]


def prepare(rec, names):
    family, q, ls, alt = rec
    slots = dict(zip(("a", "b", "c", "d", "nick", "obj"), names))
    return family, q.format(**slots), [s.format(**slots) for s in ls], alt.format(**slots)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0")
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "0")
    db = Store(tmp_path, "rules")
    try:
        yield db
    finally:
        db.db.close()


def open_book(store, text, cursor=None):
    key = store.add("travel.txt", text.encode())["id"]
    rev = store.progress(
        key, Change(revision=0, cursor=cursor if cursor is not None else len(text), confirm=True)
    )["revision"]
    return key, rev


def run(agent, key, rev, q, selection=None):
    r = asyncio.run(agent.run(key, rev, selection, q))
    assert len(r["steps"]) <= MAX_STEPS
    known = set()
    for step in r["steps"]:
        assert not step["source"] or step["source"] in known
        known.update(step["ids"])
    assert len(known) <= MAX_QUOTES
    assert len(r["items"]) <= 3
    return r


@pytest.mark.parametrize("record", CASES, ids=[r[0] for r in CASES])
@pytest.mark.parametrize("names", NAMES, ids=["first", "renamed"])
@pytest.mark.parametrize("positive", [True, False])
def test_distant_facts_and_counterexamples(store, record, names, positive, monkeypatch):
    captured = []
    original = Session.register_evidence

    def capture(self, *args, **kwargs):
        ids = original(self, *args, **kwargs)
        captured.extend(ids.keys())
        return ids

    monkeypatch.setattr(Session, "register_evidence", capture)
    _, question, facts, wrong = prepare(record, names)
    a, b, c, _, _, obj = names
    gap = "\n".join(
        f"第{k}章 河畔\n{a}回到码头。{c}还在找人。\n{b}听见晚钟又响了一次。\n报纸上登了今天的行情。\n{obj}放在了哪儿？"
        for k in range(2, 112)
    )
    lines = facts if positive else facts[:-1] + [wrong]
    body = "第一章 初见\n" + ("\n" + gap + "\n第120章 再会\n").join(lines) + "\n"
    key, rev = open_book(store, body + "尾声\n" + facts[-1], len(body))
    agent = ReadingAgent(store)
    result = run(agent, key, rev, question)
    assert [x["text"] for x in result["items"]] == (facts if positive else [])
    assert sum(b - a for a, b in set(captured)) <= MAX_CHARS
    if positive:
        spans = {(body.index(line), body.index(line) + len(line)) for line in lines}
        assert spans <= set(captured)
    else:
        assert result["status"] == "INSUFFICIENT"


GIVEN = ["江平的领航员是舒彤。", "杜娟是舒彤的助手。", "杜娟把救生衣借给顾琪。"]
Q = "请问，江平的领航员的助手把救生衣借给谁了？"
GAP = (
    "\n第二章 日常\n"
    + "江平的领航员曾把救生衣借给谁？\n舒彤在开会。\n杜娟检查救生衣。\n" * 90
    + "\n第三章 海上\n"
)


def test_two_followups_are_attested_and_rewind_drops_the_last_link(store):
    visible = GAP.join(GIVEN)
    key, rev = open_book(store, visible)
    agent = ReadingAgent(store)
    result = run(agent, key, rev, Q)
    assert [x["text"] for x in result["items"]] == GIVEN
    first, second, third = result["steps"]
    assert second["source"] in first["ids"] and third["source"] in second["ids"]
    for stop, expected in [(visible.index(GIVEN[-1]), []), (len(visible), GIVEN)]:
        rev = store.progress(key, Change(revision=rev, cursor=stop, confirm=True))["revision"]
        assert [x["text"] for x in run(agent, key, rev, Q)["items"]] == expected


@pytest.mark.parametrize(
    "fact",
    [
        "听说江平的领航员是舒彤。",
        "江平的领航员是舒彤。\n另一个港口的江平也在码头。\n江平的领航员是谢文。",
        "舒彤的领航员是江平。",
        "江平的领航员是江平。",
        "第二章 江平的领航员是舒彤。",
    ],
)
def test_ambiguous_or_unreliable_role_cannot_start_a_chain(store, fact):
    key, rev = open_book(store, GAP.join([fact, *GIVEN[1:]]))
    assert not run(ReadingAgent(store), key, rev, Q)["items"]


def checked_answers(store, text, question, *, decision="members"):
    key, rev = open_book(store, text)
    for adapter in (None, ControlledReader(choice=decision)):
        result = run(ReadingAgent(store, adapter), key, rev, question)
        assert not result["fallback"]
        yield [item["text"] for item in result["items"]]


@pytest.mark.parametrize(
    "name",
    [
        "个好人",
        "教数学的",
        "男的",
        "一位老人",
        "临时来的",
        "某人",
        "一名教师",
        "数学老师",
        "位长者",
        "年轻人",
        "实习生",
        "好人",
        "周女士",
    ],
)
def test_descriptor_does_not_supply_a_name(store, name):
    for answer in checked_answers(
        store, f"江平的老师是{name}。", "江平的老师叫什么名字？", decision="abstain"
    ):
        assert not answer


@pytest.mark.parametrize("name", ["周泽", "林一帆", "司马青云"])
def test_descriptor_does_not_hide_a_named_person(store, name):
    definition = f"江平的老师是{name}。"
    for answer in checked_answers(
        store, "江平的老师是个好人。\n" + definition, "江平的老师是谁？", decision="last_in_book"
    ):
        assert answer == [definition]


def test_title_can_link_an_explicit_actor_but_cannot_supply_a_name(store):
    facts = ["江平的老师是王老师。", "王老师把钥匙交给了叶松。"]
    for answer in checked_answers(
        store, "\n".join(facts), "江平的老师叫什么名字？", decision="abstain"
    ):
        assert not answer
    for answer in checked_answers(store, "\n".join(facts), "江平的老师把钥匙交给了谁？"):
        assert answer == facts


@pytest.mark.parametrize(
    "item,valid",
    [
        ("它们", False),
        ("那样东西", False),
        ("这些物品", False),
        ("某件东西", False),
        ("该物品", False),
        ("那个", False),
        ("这本日记", True),
        ("那把钥匙", True),
        ("一封信", True),
    ],
)
def test_unnamed_item_is_not_a_delivery_answer(store, item, valid):
    fact = f"张雨把{item}交给了江平。"
    for answer in checked_answers(
        store, fact, "张雨把什么交给了江平？", decision="members" if valid else "abstain"
    ):
        assert answer == ([fact] if valid else [])


@pytest.mark.parametrize(
    "lines,valid",
    [
        (["齐雨的值班记录如下。", "齐雨九点开始。", "齐雨十点结束。"], False),
        (["齐雨九点开始值班。", "齐雨十点结束值班。"], False),
        (["齐雨九点开始训练。", "齐雨十点结束值班。"], False),
        (["齐雨九点开始训练。", "齐雨十点结束训练。"], True),
    ],
)
def test_interval_needs_explicit_activity(store, lines, valid):
    q = "齐雨从开始训练到结束训练过了多久？"
    for answer in checked_answers(
        store, "\n".join(lines), q, decision="members" if valid else "abstain"
    ):
        assert answer == (lines if valid else [])


def test_bare_start_and_end_are_valid_when_the_subject_is_the_activity(store):
    lines = ["校队训练九点开始。", "校队训练十点结束。"]
    for answer in checked_answers(store, "\n".join(lines), "从开始训练到结束训练相隔多久？"):
        assert answer == lines
    for answer in checked_answers(
        store, "\n".join(lines), "从开始值班到结束值班相隔多久？", decision="abstain"
    ):
        assert not answer


def test_repeated_identity_is_corroboration_and_keeps_followup_budget(store):
    definitions = ["江平的助手是张雨。", "张雨是江平的助手。"]
    fact = "张雨把密信交给了陆晨。"
    text = "\n第二章 航行\n".join(definitions * 5 + [fact])
    for answer in checked_answers(store, text, "江平的助手是谁？", decision="first"):
        assert len(answer) == 1 and answer[0] in definitions
    for answer in checked_answers(store, text, "江平的助手把密信交给了谁？", decision="pair"):
        assert len(answer) == 2 and answer[0] in definitions and answer[1] == fact


@pytest.mark.parametrize("other", ["江平的助手是林静。", "林静是江平的助手。"])
def test_repeated_name_does_not_hide_an_older_conflict(store, other):
    text = other + "\n" + "江平的助手是张雨。\n" * 12 + "张雨把密信交给陆晨。"
    for answer in checked_answers(store, text, "江平的助手把密信交给了谁？", decision="conflict"):
        assert not answer


def test_rare_action_survives_many_handoffs_of_the_same_item(store):
    correct = "刘星把钥匙借给了林茵。"
    noise = "刘星把钥匙还给了顾洋。\n" * 100
    question = "钥匙被刘星借给了谁？"
    text = noise + "第八章 雨声\n" + correct + "\n第二百章 风声\n" + noise
    key, rev = open_book(store, text)
    assert [x["text"] for x in run(ReadingAgent(store), key, rev, question)["items"]] == [correct]


@pytest.mark.parametrize(
    "question,lines",
    [
        ("叶明的老师把小提琴借给了谁？", ["老李是叶明的老师。", "老李把小提琴还给了韩真。"]),
        ("小提琴被叶明借给了谁？", ["叶明把小提琴借给了别人。"]),
        ("小提琴被谁借给了叶明？", ["叶明把小提琴借给了韩真。"]),
        ("韩真用笔名把信寄给谁？", ["韩真说：“我听说老李的笔名叫清溪。”", "清溪把信寄给了刘辉。"]),
        ("青禾从报到到离场相隔几分钟？", ["海潮八点报到。", "海潮九点离场。"]),
        ("从报到到离场相隔几分钟？", ["演员团20:11报到。", "另一支演出队20:37离场。"]),
        ("从签到到离场相隔多久？", ["参观组八点签到。", "参观组九点离场。", "参观组十二点离场。"]),
        ("简清的助手把合同交给了谁？", ["简清的助手是程豪。", "程豪没有把合同交给郑米。"]),
        ("章成的老师把图纸交给了谁？", ["余晴曾经教过章成南。", "余晴把图纸交给了周雨。"]),
        ("章成的老师帮助过谁？", ["余晴曾经教过章成的女儿。", "余晴帮助过周雨。"]),
        ("章成的老师帮助过谁？", ["余晴是章成的老师。", "余晴帮助过某个人。"]),
        ("林青的编辑帮过谁？", ["林青的编辑是韩霞。", "林青帮助过孟欣。"]),
        ("林青的编辑帮助的人是哪个？", ["林青的编辑是韩霞。", "林青帮助过孟欣。"]),
        ("林青的编辑是不是把请柬寄给了邱明？", ["林青的编辑是韩霞。", "林青把请柬寄给了邱明。"]),
        ("林青的编辑把请柬寄给了谁？", ["林青的编辑是韩霞。", "韩霞把请柬寄给了旁人。"]),
        ("林青的编辑把请柬寄给了谁？", ["林青的编辑是韩霞。", "韩霞把请柬寄给了韩霞本人。"]),
        ("简清的老师的助手把合同交给了谁？", ["简清的老师是程豪。", "李齐把合同交给郑米。"]),
        ("成渝把什么东西交给了江可？", ["成渝把东西交给了江可。"]),
        (
            "听说陈景的助手拿了钥匙，陈景的助手把钥匙交给了谁？",
            ["陈景的助手是李明。", "李明把背包交给赵亮。"],
        ),
        ("杨琴收到的雨伞被她放在哪里？", ["杨琴收到的雨伞很旧。", "雨衣放在墙角。"]),
    ],
)
def test_weak_or_conflicting_candidates_still_abstain(store, question, lines):
    key, rev = open_book(store, "\n".join(lines))
    assert run(ReadingAgent(store), key, rev, question)["status"] == "INSUFFICIENT"


@pytest.mark.parametrize(
    "question,lines",
    [
        ("谁是苏丹的前台主管？", ["黄橙是苏丹的前台主管。"]),
        ("韩宁的搭档的助手是谁？", ["韩宁的搭档是方晴。", "林丹是方晴的助手。"]),
        ("谁是方晴的老师？", ["方晴的老师是周泽。"]),
        ("方晴的老师帮过谁？", ["方晴的老师是周泽。", "周泽帮了田峰。"]),
        ("谁曾经救了方晴的老师？", ["方晴的老师是周泽。", "田峰救了周泽。"]),
        ("请问，青伞被谁送给了洪清？", ["段超把青伞送给了洪清。"]),
        ("朱明的老师的笔名是什么？", ["郑丽是朱明的老师。", "郑丽的笔名是红雨。"]),
        (
            "简清的老师用笔名把合同寄给了谁？",
            ["简清的老师是程豪。", "程豪的笔名是青竹。", "青竹把合同寄给了郑米。"],
        ),
        ("从报到到离场相隔几分钟？", ["旅游团10:13报到。", "旅游团10:35离场。"]),
        ("前文中，岳阳的同事曾经帮助过谁？", ["陈峰是岳阳的同事。", "陈峰帮助过蓝珂。"]),
    ],
)
def test_rephrase_does_not_change_roles(store, question, lines):
    key, rev = open_book(store, "\n第九章 离别\n".join(lines))
    result = run(ReadingAgent(store), key, rev, question)
    assert [x["text"] for x in result["items"]] == lines


def test_partial_heading_and_clipped_line_never_become_fragments(store):
    q = "从报到到离场相隔几分钟？"
    body = "第一章 旅游团10:13报到。\n旅游团10:35离场。\n旅游团10:13报到"
    key, rev = open_book(store, body + "。", len(body))
    agent = ReadingAgent(store)
    assert not run(agent, key, rev, q)["items"]


@pytest.mark.parametrize(
    "question,answer,distractor",
    [
        ("谁把徽章递给了池元的师父？", "陆佳把徽章递给了纪亮。", "纪亮把徽章递给了陆佳。"),
        ("谁帮助过池元的师父？", "陆佳帮助过纪亮。", "纪亮帮助过陆佳。"),
        ("池元的师父把徽章递给谁？", "纪亮把徽章递给陆佳。", "陆佳把徽章递给了纪亮。"),
        ("谁是池元的师父？", None, "池元是纪亮的徒弟。"),
    ],
)
def test_inbound_and_outbound_roles_must_not_be_swapped(store, question, answer, distractor):
    intro = "纪亮是池元的师父。"
    key, rev = open_book(store, intro + GAP + (answer or distractor))
    agent = ReadingAgent(store)
    result = run(agent, key, rev, question)
    assert [i["text"] for i in result["items"]] == [intro] + ([answer] if answer else [])
    if answer:
        key, rev = open_book(store, intro + GAP + distractor)
        assert not run(agent, key, rev, question)["items"]


@pytest.mark.parametrize(
    "question,lines",
    [
        ("那个送来药品的“他”是谁？", ["宋亮是裴乐的舅舅。", "裴乐喊了一声舅舅，他送来两箱药品。"]),
        ("冯苏是邮差的什么亲戚？", ["只有邮差宁卓还留在门口。", "冯苏是宁卓的姐姐。"]),
        ("盒子上画了什么，里面放了什么？", ["木盒上画着小鹿。", "木盒里面放着一封请柬。"]),
        (
            "调整前后分别在哪天几点集合？",
            ["大家周三七点集合。", "通知把集合从周三调到周四，时间不变。"],
        ),
        (
            "刘源的推测和方静实际藏纸条的位置分别是哪里？",
            ["方静把纸条藏进书桌。", "刘源认为纸条还在口袋里。"],
        ),
        (
            "哥哥检查过什么，之后清单到了哪位经理手中？",
            ["哥哥叫左云，弟弟叫左风。", "左云把清单检查了一遍。", "左云把清单交给经理金禾。"],
        ),
        (
            "笔名小舟和用小舟落款的分别是谁？",
            [
                "吴天说：“我也用小舟这个名字。”",
                "有人送来一幅油画，落款是小舟。",
                "真正递交油画的人是李淼，落款是她借用的。",
            ],
        ),
    ],
)
def test_indirect_subject_needs_its_original_source(store, question, lines):
    agent = ReadingAgent(store)
    for omit in [None, *range(len(lines))]:
        body = GAP.join(line if i != omit else "晚风吹过。" for i, line in enumerate(lines))
        key, rev = open_book(store, body + "\n" + lines[-1], len(body))
        actual = run(agent, key, rev, question)
        assert [v["text"] for v in actual["items"]] == (lines if omit is None else [])


def test_relative_clock_needs_the_actual_event_and_consecutive_records(store):
    first, second = "早上七点，汽笛响了。", "半小时后，万露到达机场。"
    q = "根据上下文推断，万露到达机场时是几点？"
    for gap, event, want in [
        ("\n", second, [first, second]),
        (GAP, second, []),
        ("\n", second.replace("到达", "离开"), []),
    ]:
        key, rev = open_book(store, first + gap + event)
        assert [v["text"] for v in run(ReadingAgent(store), key, rev, q)["items"]] == want


@pytest.mark.parametrize(
    "question,story",
    [
        (
            "盒子上画了什么，里面放了什么？",
            "木盒上画着小鹿。\n铁盒上画着鲜花。\n木盒里面放着一封请柬。",
        ),
        ("盒子上画了什么，里面放了什么？", "木盒上画着小鹿。\n铁盒里面放着一封请柬。"),
        ("那个拿来礼物的“她”是谁？", "梅红是金晨的阿姨。\n方静喊了一声阿姨，她拿来一份礼物。"),
        ("从暂停训练到恢复训练相隔多久？", "校队九点暂停训练。\n校队十点恢复供电。"),
        ("从报到到离场相隔多久，谁来接他？", "校队九点报到。\n校队十点离场。"),
    ],
)
def test_ambiguous_or_incomplete_bridge_is_not_a_proof(store, question, story):
    key, rev = open_book(store, story)
    assert not run(ReadingAgent(store), key, rev, question)["items"]


PARAPHRASES = [
    (
        "邮轮上的译员",
        "顾鹏的随行翻译是薛英。",
        "薛英把船票递给了程曼。",
        "薛英把护照递给了程曼。",
        [
            "顾鹏的随行翻译把船票递给了谁？",
            "船票被顾鹏的随行翻译递给谁了？",
            "我想知道，顾鹏的随行翻译曾把船票递给谁？",
            "顾鹏的随行翻译把船票递给的人是谁？",
            "顾鹏的随行翻译将船票递给了哪位？",
            "可以告诉我顾鹏的随行翻译把船票递给谁了吗？",
        ],
    ),
    (
        "拼图",
        "谭斌是邹墨的表弟。",
        "叶芬把拼图送给了谭斌。",
        "谭斌把拼图送给了叶芬。",
        [
            "谁把拼图送给了邹墨的表弟？",
            "拼图是被谁送给邹墨的表弟的？",
            "是谁把拼图送给邹墨的表弟的？",
            "哪位把拼图送给了邹墨的表弟？",
            "邹墨的表弟收到的拼图是谁送的？",
            "请问，拼图被谁送给了邹墨的表弟呢？",
        ],
    ),
    (
        "游戏",
        "翟宁的队友是蒋若薇。",
        "蒋若薇帮助过杜鹃。",
        "杜鹃帮助过蒋若薇。",
        [
            "翟宁的队友帮助了谁？",
            "翟宁的队友帮助过的人是谁？",
            "谁被翟宁的队友帮助过？",
            "之前，翟宁的队友曾经帮助过谁？",
            "能不能告诉我，翟宁的队友帮助的是谁？",
            "还记得翟宁的队友帮了谁吗？",
        ],
    ),
    (
        "配音",
        "艾佳的替身是文瑶。",
        "姚雪救了文瑶。",
        "姚雪救了艾佳。",
        [
            "谁救了艾佳的替身？",
            "是谁救了艾佳的替身？",
            "请问救了艾佳的替身的人是谁？",
            "哪位救了艾佳的替身？",
            "艾佳的替身是被谁救的？",
            "我想知道，艾佳的替身被谁救了呢？",
        ],
    ),
    (
        "古币",
        "冯伟是魏楠的助理。",
        "冯伟把古币借给了曾佳。",
        "冯伟把古币还给曾佳。",
        [
            "魏楠的助理把古币借给了谁？",
            "古币被魏楠的助理借给了谁？",
            "魏楠的助理把古币借给谁了？",
            "魏楠的助理借给谁古币？",
            "能告诉我，古币被魏楠的助理借给了谁吗？",
            "魏楠的助理曾经将古币借给谁？",
        ],
    ),
]


@pytest.mark.parametrize("record", PARAPHRASES, ids=[r[0] for r in PARAPHRASES])
@pytest.mark.parametrize("valid", [True, False])
def test_paraphrases_preserve_both_endpoints(store, record, valid):
    _, intro, fact, distractor, questions = record
    body = GAP.join([intro, fact if valid else distractor])
    key, rev = open_book(store, body + "\n" + fact, len(body))
    agent = ReadingAgent(store)
    for q in questions:
        quoted = [v["text"] for v in run(agent, key, rev, q)["items"]]
        assert quoted == ([intro, fact] if valid else []), q


class ControlledReader:
    """Choose each next action only from the preceding authorized observation."""

    ready = True

    def __init__(self, hops=(), *, tool="search", choice="members", hints=(), anchor=""):
        self.anchor = anchor
        self.hints = hints
        self.hops = hops
        self.tool = tool
        self.choice = choice
        self.payloads = []
        self.stages = []

    async def understand(self, data):
        self.stages.append("understand")
        self.payloads.append(data)
        return {
            "anchor": data["anchor"] or self.anchor,
            "intent": "previous" if self.tool == "previous" else "search",
            "goals": ["起点", "关联", "结果"][: max(2, len(self.hops) + 1)],
        }

    async def act(self, data):
        self.stages.append("act")
        self.payloads.append(data)
        assert sum(map(len, data["evidence"].values())) <= MAX_CHARS
        extra = {"query_terms": [self.hints[data["goal"] - 1]]} if self.hints else {}
        if not data["observations"]:
            return {"tool": self.tool, **extra}
        i = len(data["observations"]) - 1
        if i >= len(self.hops):
            return {"tool": "finish"}
        before, term = self.hops[i]
        source = next(k for k, v in data["evidence"].items() if v == before)
        assert source in data["observations"][-1]["ids"]
        return {"tool": "search", "source": source, "term": term, **extra}

    async def analyze(self, data):
        self.stages.append("analyze")
        self.payloads.append(data)
        pool = data["evidence"]
        ids = list(pool)
        if self.hints:
            # One explicit link per step. Neighbouring paragraphs, repeated
            # questions and earlier observations are not additional answers.
            support = []
            for hint, step in zip(self.hints, data["observations"], strict=True):
                matches = [i for i in step["ids"] if step["term"] in pool[i] and hint in pool[i]]
                support.append(matches[:1])
            return {"support": support}
        if self.choice == "last_in_book":
            ids = data["reading_order"][-1:]
        elif self.choice == "first":
            ids = ids[:1]
        elif self.choice == "pair":
            ids = ids[:2]
        # The scripted chain has one distinct fact per hop. An earlier
        # reading position can remove its last observation.
        if self.hops and len(ids) < len(data["goals"]):
            ids = []
        if self.choice in {"abstain", "conflict"}:
            ids = []
        return {"support": [ids for _ in data["goals"]]}

    async def reflect(self, data):
        self.stages.append("reflect")
        self.payloads.append(data)
        if self.choice == "timeout":
            raise TimeoutError
        if not data["can_select"]:
            return {"status": "CONFLICT" if self.choice == "conflict" else "INSUFFICIENT"}
        ids = data["joint_candidates"]["G1"]
        if self.choice == "group":
            ids = ["G1"]
        elif self.choice == "partial":
            ids = ids[::2]
        return {
            "status": "EVIDENCE",
            "items": [{"id": eid, "kind": "QUOTE"} for eid in reversed(ids)],
        }


@pytest.mark.parametrize("choice", ["members", "group", "partial", "bad_source", "timeout"])
def test_two_sourced_model_hops_and_independent_fallback(store, choice):
    key, rev = open_book(store, GAP.join(GIVEN))
    model = ControlledReader(
        [(GIVEN[0], "舒彤"), (GIVEN[1], "杜娟" if choice != "bad_source" else "越权")],
        choice=choice,
        anchor="江平",
        hints=("领航员是", "助手", "借给"),
    )
    result = run(ReadingAgent(store, model), key, rev, Q)
    assert model.payloads[0]["anchor"] == "" and model.payloads[1]["anchor"] == "江平"
    assert all(data["question"] == Q for data in model.payloads)
    assert model.stages[:4] == ["understand", "act", "act", "act"]
    assert result["fallback"] == ("timeout" if choice == "timeout" else None)
    if choice == "bad_source":
        assert not result["items"] and len(result["steps"]) == 2
        return
    assert [i["text"] for i in result["items"]] == ([] if choice == "partial" else GIVEN)
    assert len(result["steps"]) == 3
    assert model.stages[-2:] == ["analyze", "reflect"]


def test_direct_model_actions_use_only_the_read_prefix(store):
    prefix = GAP.join(GIVEN[:2]) + "\n"
    traces = []
    for suffix in [GIVEN[-1], "航线发生了变化。"]:
        key, rev = open_book(store, prefix + suffix, len(prefix))
        model = ControlledReader(
            [(GIVEN[0], "舒彤"), (GIVEN[1], "杜娟")],
            anchor="江平",
            hints=("领航员是", "助手", "借给"),
        )
        result = run(ReadingAgent(store, model), key, rev, Q)
        assert result["status"] == "INSUFFICIENT" and not result["fallback"]
        assert "顾琪" not in str(model.payloads)
        traces.append((result["steps"], model.payloads))
    assert traces[0] == traces[1]


@pytest.mark.parametrize("memory", ["off", "pending", "ready"])
@pytest.mark.parametrize("selection", [None, Span(3, 5)])
@pytest.mark.parametrize("engine", ["rules", "model"])
def test_question_owner_and_actual_actor_are_distinct(
    store, monkeypatch, memory, selection, engine
):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0" if memory == "off" else "1")

    class TeacherReader(ControlledReader):
        async def analyze(self, data):
            self.stages.append("analyze")
            self.payloads.append(data)
            action = "寄给" if "寄给" in data["question"] else "借给"
            return {
                "support": [
                    [i for i, v in data["evidence"].items() if "老师" in v],
                    [i for i, v in data["evidence"].items() if action in v],
                ]
            }

    text = "许安是陈星的老师。\n许安把笔借给江兰。"
    key, rev = open_book(store, text)
    for cursor, verb, accepted in [
        (19, "借", True),
        (19, "寄", False),
        (9, "借", False),
        (19, "借", True),
    ]:
        if cursor != store.meta(key)["cursor"]:
            rev = store.progress(key, Change(revision=rev, cursor=cursor, confirm=True))["revision"]
        if memory == "ready":
            while job := store.claim():
                store.finish(job, [])
        question = f"陈星的老师把笔{verb}给谁？"
        model = TeacherReader(anchor="陈星") if engine == "model" else None
        result = run(ReadingAgent(store, model), key, rev, question, selection)
        assert result["engine"] == engine and result["fallback"] is None
        assert [(i["start"], i["end"]) for i in result["items"]] == (
            [(0, 9), (10, 19)] if accepted else []
        )
        if model:
            assert model.payloads[1]["anchor"] == "陈星"
            assert model.stages[:3] == ["understand", "act", "act"]
            assert "reflect" in model.stages
            if cursor == 9:
                assert "江兰" not in str(model.payloads)


@pytest.mark.parametrize("memory", ["0", "1"])
@pytest.mark.parametrize("engine", ["rules", "model"])
def test_previous_uses_last_literal_mention_or_original_selection(
    store, monkeypatch, memory, engine
):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", memory)
    lines = ["周岚把银钥匙交给林越。", "林越把银钥匙交给许芒。", "许芒把银钥匙交给石宁。"]
    text = f"第一章 渡口\n{lines[0]}\n第二章 夜航\n林越把铜钥匙交给方舟。\n{lines[1]}\n第三章 灯塔\n{lines[2]}\n"
    key, rev = open_book(store, text)
    for cursor, selection, expected in [
        (69, None, 1),
        (69, Span(60, 63), 1),
        (69, Span(41, 44), 0),
        (50, None, 0),
        (19, None, None),
        (69, None, 1),
    ]:
        if store.meta(key)["cursor"] != cursor:
            rev = store.progress(key, Change(revision=rev, cursor=cursor, confirm=True))["revision"]
        model = ControlledReader(tool="previous", anchor="银钥匙") if engine == "model" else None
        q = "上次在哪提到？" if selection else "银钥匙上次在哪提到？"
        result = run(ReadingAgent(store, model), key, rev, q, selection)
        assert result["engine"] == engine and result["fallback"] is None
        assert [s["tool"] for s in result["steps"]] == ["previous"]
        assert [i["text"] for i in result["items"]] == (
            [] if expected is None else [lines[expected]]
        )
        if model:
            assert model.payloads[1]["anchor"] == "银钥匙"
            assert ("reflect" in model.stages) == (expected is not None)


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "prompt,tool",
    [
        ("山泉上次在哪提到？", "previous"),
        ("上次在哪提到山泉？", "previous"),
        ("上次在哪里提到了“山泉”？", "previous"),
        ("山泉上次在哪里提到的？", "previous"),
        ("山泉上次出现在哪里？", "previous"),
        ("第一次在哪里提到山泉？", "first"),
    ],
)
def test_search_does_not_authorize_an_arbitrary_occurrence(store, selected, prompt, tool):
    text = "山泉流过山谷。\n山泉流过村庄。"
    key, rev = open_book(store, text)
    start = text.rindex("山泉")
    selection = Span(start, start + 2) if selected else None

    class CurrentHit(ControlledReader):
        async def analyze(self, data):
            wrong = next(eid for eid, quote in data["evidence"].items() if "村庄" in quote)
            return {"support": [[wrong] for _ in data["goals"]]}

    model = CurrentHit(anchor="山泉")
    result = run(ReadingAgent(store, model), key, rev, prompt, selection)
    assert not result["items"] and not result["fallback"]
    assert "reflect" in model.stages
    correct = ControlledReader(tool=tool, anchor="山泉")
    result = run(ReadingAgent(store, correct), key, rev, prompt, selection)
    assert [i["text"] for i in result["items"]] == ["山泉流过山谷。"]


@pytest.mark.parametrize("prompt", ["上次在哪提到？", "上回在哪提及？", "第一次提到谁？"])
def test_position_words_never_become_their_own_anchor(store, prompt):
    key, rev = open_book(store, "上次见他时，我想起上回的事。\n上次出发时，上回的客人都在。")
    result = run(ReadingAgent(store), key, rev, prompt)
    assert result["status"] == "INSUFFICIENT" and not result["steps"]


def test_query_projects_only_the_unresolved_hop(store, monkeypatch):
    from backend.reading_agent.runtime import recall

    searches = []
    original = recall._matches

    def observe(prefix, alternatives, eligible, limit=2):
        searches.append(alternatives[0])
        return original(prefix, alternatives, eligible, limit)

    monkeypatch.setattr(recall, "_matches", observe)
    key, rev = open_book(store, GAP.join(GIVEN))
    result = run(ReadingAgent(store), key, rev, Q)
    assert [i["text"] for i in result["items"]] == GIVEN
    assert searches == [("江平", "领航员"), ("舒彤", "助手"), ("杜娟", "救生衣", "借给")]


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("model", [False, True])
def test_recipient_help_and_role_require_three_links(store, selected, model):
    first = "叶丹把画册送给许卓。"
    help_line = "许卓帮助林晴。"
    post = "林晴是编辑部的校对员。"
    q = "叶丹赠送画册的对象帮助了谁，受助者在编辑部担任什么？"
    text = GAP.join([first, help_line, post])
    key, rev = open_book(store, text)
    selection = Span(0, 2) if selected else None
    for at, expected in [(len(text), [first, help_line, post]), (text.index(post), [])]:
        if store.meta(key)["cursor"] != at:
            rev = store.progress(key, Change(revision=rev, cursor=at, confirm=True))["revision"]
        adapter = (
            ControlledReader([(first, "许卓"), (help_line, "林晴")], anchor="叶丹")
            if model
            else None
        )
        result = run(ReadingAgent(store, adapter), key, rev, q, selection)
        assert result["fallback"] is None
        assert [i["text"] for i in result["items"]] == expected
        if adapter:
            assert adapter.payloads[1]["anchor"] == "叶丹"
            assert "reflect" in adapter.stages
            if not expected:
                assert post not in str(adapter.payloads)
