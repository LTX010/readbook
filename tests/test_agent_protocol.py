"""Check planner compatibility and joint evidence on small independent stories."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.agent import ReadingAgent, Span
from backend.inference import Action
from backend.joint import linked_answer
from backend.main import Change
from backend.planning import MAX_CHARS, MAX_QUOTES, Rejected, Session
from backend.storage import Store


@pytest.fixture
def story(tmp_path):
    store = Store(tmp_path, "rules")

    def create(text, term, question, cursor=None):
        key = store.add("example.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
        start = text.index(term)
        selection = Span(start, start + len(term))
        agent = ReadingAgent(store)
        session = Session(agent.tools(key, 1, selection), question)

        def run(model):
            agent.model = model
            return asyncio.run(agent.run(key, 1, selection, question))

        return session, run

    try:
        yield create
    finally:
        store.db.close()


def test_echo_uses_exact_original_position_and_deduplication(story):
    session, _ = story("陆桥在山下。\n陆桥在屋内。", "陆桥", "上次在哪？")
    action = Action.model_validate_json('{"tool":"previous","source":null,"term":" 陆桥 "}')
    assert session.execute(action)["ids"] == []
    with pytest.raises(Rejected, match="duplicate"):
        session.execute(Action(tool="previous"))


def test_followup_must_occur_in_the_specified_source(story):
    text = "时雨把信交给程安。\n程安见到了余青。"
    session, _ = story(text, "时雨", "时雨把信交给谁？")
    session.execute(Action(tool="relations", term="时雨"))
    valid = Action(tool="first", source=" e1 ", term=" 程安 ")
    assert session.resolve(valid).term == "程安"
    for source, term in [("", "程安"), ("E8", "时雨"), ("E1", "余青"), ("E1", ""), ("E1", "程 安")]:
        with pytest.raises(Rejected, match="invalid_action"):
            session.resolve(Action(tool="search", source=source, term=term))


@pytest.mark.parametrize("take", ["all", "group", "first", "second", "none"])
def test_evidence_group_is_a_hint_not_permission_to_append(story, take):
    lines = ["“浮云的真名叫什么？”", "“他叫做林澄。”"]
    _, run = story("\n".join(lines), "浮云", "浮云的真名叫什么？")
    actions = iter([{"tool": "search", "term": "浮云"}, {"tool": "finish"}])

    async def plan(data):
        return next(actions)

    async def choose(data):
        assert len(data["joint_candidates"]) == 1
        ids = data["joint_candidates"]["G1"]
        assert data["selectable_ids"] == ["G1"]
        assert [data["evidence"][i] for i in ids] == lines
        assert data["reading_order"] == ids
        selection = {"all": ids, "group": ["G1"], "first": ids[:1], "second": ids[1:], "none": []}[
            take
        ]
        return {
            "status": "EVIDENCE" if selection else "INSUFFICIENT",
            "items": [{"id": i, "kind": "QUOTE"} for i in selection],
        }

    result = run(SimpleNamespace(ready=True, plan=plan, choose=choose))
    assert result["engine"] == "model" and result["fallback"] is None
    assert [i["text"] for i in result["items"]] == (lines if take in ("all", "group") else [])


def test_group_uses_original_order_and_cannot_see_unread_reply(story):
    a, b = "赵青按下测试按钮。", "读数：八分。"
    text = a + "\n" + b
    q = "赵青测试得了几分？"
    session, _ = story(text, "赵青", q)
    session.spans = {"E1": (len(a) + 1, len(text)), "E2": (0, len(a))}
    payload = session.payload()
    assert payload["joint_candidates"] == [["E2", "E1"]]
    assert payload["reading_order"] == ["E2", "E1"]
    before, _ = story(text, "赵青", q, cursor=len(a))
    before.execute(Action(tool="search"))
    assert before.payload()["joint_candidates"] == []
    assert b not in str(before.payload())


@pytest.mark.parametrize(
    "term,question,first,second",
    [
        ("古画", "竞拍古画时，乔朗开价多少？", "“八百元。”", "为古画开价的人是乔朗。"),
        ("赵青", "赵青测出了几分？", "赵青走上前完成了测试。", "成绩：九分。"),
        ("雾刃", "传说中雾刃击败过哪位选手？", "书里有关于雾刃的传说。", "此物击败过选手李武。"),
        (
            "风盾",
            "施展风盾的人会付出什么代价？",
            "“什么是风盾？”",
            "施展此术时，施展者会消耗全部体力。",
        ),
    ],
)
def test_pairs_need_both_passages_and_no_chapter_break(term, question, first, second):
    def lookup(gap):
        text = first + gap + second
        a, b = (0, len(first)), (len(first + gap), len(text))
        return linked_answer(term, question, {b: second, a: first}, text)

    assert len(lookup("\n")) == 2
    assert not lookup("\n第三章 新人\n")


@pytest.mark.parametrize(
    "gap,reply",
    [
        ("\n轮到李雨上前。\n", "得分：八分。"),
        ("\n", "李雨的成绩：八分。"),
        ("\n", "读数：八米。"),
        ("\n", "预计成绩：八分。"),
    ],
)
def test_measurement_excludes_another_subject_or_unit(gap, reply):
    first = "赵青按下测试按钮。"
    text = first + gap + reply
    quotes = {(0, len(first)): first, (len(first + gap), len(text)): reply}
    assert not linked_answer("赵青", "赵青测试得了几分？", quotes, text)


@pytest.mark.parametrize(
    "term,question,text",
    [
        ("赵青", "赵青测出了几米？", "赵青没参加测试。\n读数：八米。"),
        ("赵青", "赵青测试得了几分？", "赵青看着李雨按下测试按钮。\n得分：九分。"),
        ("赵青", "赵青测试得了几分？", "赵青按下测试按钮。\n轮到李雨上前。\n得分：九分。"),
        ("赵青", "赵青测试得了几分？", "赵青按下测试按钮。\n读数：九分钟。"),
        ("浮云", "浮云的真名叫什么？", "“浮云的真名叫什么？”\n“我只知道他姓王。”"),
        ("浮云", "浮云的真名叫什么？", "“浮云的真名叫什么？”\n“他不叫做林澄。”"),
        ("古画", "竞拍古画时，乔朗开价多少？", "“八百元。”\n为古画开价的人不是乔朗。"),
    ],
)
def test_unproven_pairs_do_not_pass_as_joint_or_keyword_evidence(story, term, question, text):
    session, run = story(text, term, question)
    session.execute(Action(tool="search"))
    assert session.payload()["joint_candidates"] == []
    assert run(None)["status"] == "INSUFFICIENT"

    async def choose(data):
        ids = data["evidence"]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

    result = run(SimpleNamespace(ready=True, choose=choose))
    assert result["engine"] == "model" and result["status"] == "INSUFFICIENT"


def test_direct_measurement_is_still_evidence(story):
    _, run = story("赵青测试得了九分。", "赵青", "赵青测试得了几分？")
    assert run(None)["status"] == "RAW_ONLY"


@pytest.mark.parametrize(
    "rule",
    [
        "魏松说：“如果下周达不到六段，那么就要离队。”",
        "“需要达到六段才能留队。”魏松说。",
        "魏松说测试最低要求是六段。",
        "魏松郑重地说道：“测试至少要达到六段才能留队。”",
    ],
)
def test_minimum_and_observed_reading_are_different_facts(story, rule):
    result = "魏松测试得了四段。"
    text = result + "\n" + rule
    question = "魏松在测试时说至少要达到几段才能留队？"
    _, before = story(text, "魏松", question, cursor=len(result))
    assert before(None)["status"] == "INSUFFICIENT"
    _, minimum = story(text, "魏松", question)
    assert [item["text"] for item in minimum(None)["items"]] == [rule]
    _, actual = story(text, "魏松", "魏松测试得了几段？")
    assert [item["text"] for item in actual(None)["items"]] == [result]


@pytest.mark.parametrize(
    "text",
    [
        "魏松完成测试。\n成绩：九分。",
        "魏松至少等了三天，测试得了九分。",
        "魏松说测试至少要九分钟。",
        "魏松说测试并不是至少要九分。",
        "魏松听说测试至少要九分。",
        "魏松说这次测试不到九分。",
        "魏松在场，沈遥说测试至少要九分。",
        "魏松说自己测试至少得了九分。",
        "魏松从没说过测试至少要九分才能留队。",
        "魏松从来不说测试至少要九分才能留队。",
        "魏松没有说测试至少要九分才能留队。",
        "魏松说自己刚刚入队，沈遥说测试至少要六分才能留队。",
        "魏松只说过自己得了五分，测试至少要六分才能留队这句话是沈遥说的。",
        "沈遥说测试至少要九分才能留队，魏松说他还不清楚。",
        "魏松说测试至少要九分才能留队的消息是假的。",
        "“测试至少要九分才能留队。”沈遥说，魏松表示赞同。",
    ],
)
def test_minimum_requires_a_supported_threshold(story, text):
    _, run = story(text, "魏松", "魏松说测试至少要几分才能留队？")
    assert run(None)["status"] == "INSUFFICIENT"

    async def choose(data):
        return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    result = run(SimpleNamespace(ready=True, choose=choose))
    assert result["engine"] == "model" and not result["items"]


@pytest.mark.parametrize("rule", ["魏松测试至少得九分。", "魏松测试九分才能过关。"])
def test_minimum_is_not_an_observed_score(story, rule):
    _, run = story(rule, "魏松", "魏松测试得了几分？")
    assert run(None)["status"] == "INSUFFICIENT"


BID_QUESTION = "竞拍古琴时，黎东头一回出价多少？"
PRICE = "“八十两。”"
BIDDER = "喊价之人，正是黎东，对于这把古琴，他没有多少预算。"


@pytest.mark.parametrize(
    "term,question",
    [
        ("古琴", BID_QUESTION),
        ("黎东", BID_QUESTION),
        ("古琴", "黎东为古琴出价多少？"),
    ],
)
def test_direct_amount_binds_actor_and_lot(story, term, question):
    bid = "黎东为古琴出价八十两，余钱不多。"
    _, run = story("黎东为玉佩出价十两。\n" + bid, term, question)
    assert [item["text"] for item in run(None)["items"]] == [bid]


@pytest.mark.parametrize("take", ["both", "price", "bidder"])
def test_bidder_explanation_is_not_a_denial_or_a_second_bid(story, take):
    text = PRICE + "\n人群一阵骚动。\n" + BIDDER
    _, run = story(text, "古琴", BID_QUESTION)
    assert [item["text"] for item in run(None)["items"]] == [PRICE, BIDDER]

    async def choose(data):
        ids = data["joint_candidates"]["G1"]
        assert [data["evidence"][i] for i in ids] == [PRICE, BIDDER]
        keep = {"both": ids, "price": ids[:1], "bidder": ids[1:]}[take]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in keep]}

    answer = run(SimpleNamespace(ready=True, choose=choose))
    assert answer["engine"] == "model" and answer["fallback"] is None
    assert [i["text"] for i in answer["items"]] == ([PRICE, BIDDER] if take == "both" else [])


@pytest.mark.parametrize(
    "line",
    [
        "为古琴出价的人是沈遥，黎东在一旁观看。",
        "黎东说，为古琴喊价的人是沈遥。",
        "为古琴出价的人不是黎东，他没有那么多钱。",
        "有人猜测为古琴出价的人是黎东。",
        "为玉佩出价的人是黎东，他还看中了古琴。",
        "为玉佩出价的人是黎东，对于这把古琴，他没有兴趣。",
        "为古琴出价的人是黎东，这个说法并不属实。",
        "黎东看着沈遥为古琴出价三十两。",
        "黎东听说古琴起拍价八十两，决定出价。",
        "换了一件拍品。\n为古琴出价的人是黎东。",
        "另一个人又喊价了。\n为古琴出价的人是黎东。",
        "“九十两。”\n为古琴出价的人是黎东。",
        "第三章 重逢\n为古琴出价的人是黎东。",
    ],
)
def test_bid_requires_one_matching_bidder_item_and_amount(story, line):
    session, run = story(PRICE + "\n" + line, "古琴", BID_QUESTION)
    session.execute(Action(tool="search"))
    assert not session.payload()["joint_candidates"]
    assert run(None)["status"] == "INSUFFICIENT"


def test_bid_needs_an_already_read_amount_and_attribution(story):
    text = "古琴开始竞拍。\n" + PRICE + "\n" + BIDDER
    session, run = story(text, "古琴", BID_QUESTION, cursor=text.index(BIDDER))
    session.execute(Action(tool="search"))
    assert not session.payload()["joint_candidates"]
    assert BIDDER not in str(session.payload())
    assert run(None)["status"] == "INSUFFICIENT"


def test_model_cannot_resolve_competing_prices_by_omitting_one(story):
    text = PRICE + "\n“九十两。”\n为古琴出价的人是黎东。"
    _, run = story(text, "古琴", BID_QUESTION)

    async def choose(data):
        assert not data.get("joint_candidates") and PRICE in data["evidence"].values()
        ids = [eid for eid, quote in data["evidence"].items() if quote != PRICE]
        assert len(ids) == 2
        return {"status": "EVIDENCE", "items": [{"id": eid, "kind": "QUOTE"} for eid in ids]}

    result = run(SimpleNamespace(ready=True, choose=choose))
    assert result["engine"] == "model" and not result["items"]


def test_in_sentence_price_after_auction_setting(story):
    line = "拍卖古琴时，黎东出价八十两。"
    _, run = story(line, "古琴", BID_QUESTION)
    assert [item["text"] for item in run(None)["items"]] == [line]


@pytest.mark.parametrize("prefix", ["黎东为古琴出价八十两", PRICE + "\n为古琴出价的人是黎东"])
@pytest.mark.parametrize(
    "tail,accepted",
    [
        ("，是真的吗？", False),
        ("，这绝不是事实。", False),
        ("，后来证实这是假的。", False),
        ("，这个消息并不可靠。", False),
        ("，这个说法不对。", False),
        ("，此事纯属捏造。", False),
        ("，这只是传闻。", False),
        ("，之后没有再出价。", True),
        ("，他手头没有多少钱了。", True),
        ("，余钱不多。", True),
    ],
)
def test_bid_checks_what_the_later_clause_denies(story, prefix, tail, accepted):
    text = prefix + tail
    _, run = story(text, "古琴", "黎东为古琴出价多少？")

    async def choose(data):
        return {
            "status": "EVIDENCE",
            "items": [{"id": i, "kind": "QUOTE"} for i in data["evidence"]],
        }

    for model in (None, SimpleNamespace(ready=True, choose=choose)):
        result = run(model)
        assert result["fallback"] is None
        assert [item["text"] for item in result["items"]] == (text.splitlines() if accepted else [])
        assert (result["status"] == "INSUFFICIENT") != accepted


def test_plain_search_preserves_followup_budget(story):
    text = "\n".join(f"秋水在第{i}天收到了来信。" for i in range(15))
    session, _ = story(text, "秋水", "秋水收到了什么？")
    session.execute(Action(tool="search"))
    assert 0 < len(session.spans) <= MAX_QUOTES - 2
    assert session.chars <= MAX_CHARS * 3 // 4
    assert session.remaining > 0


def test_repeated_root_search_enters_selection_once(story):
    _, run = story("余青是裁缝。", "余青", "余青是什么人？")
    actions = iter([{"tool": "search"}, {"tool": "search", "term": "余青"}])

    async def plan(payload):
        return next(actions)

    async def choose(payload):
        return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    out = run(SimpleNamespace(ready=True, plan=plan, choose=choose))
    assert out["engine"] == "model" and out["fallback"] is None
    assert len(out["steps"]) == 1
    assert out["tools"].count("search") == out["tools"].count("select") == 1
    assert out["items"][0]["text"] == "余青是裁缝。"


def test_unknown_overlapping_and_oversized_groups_are_rejected(story):
    session, _ = story("星火是化名。", "星火", "星火是谁？")
    session.spans = {f"E{i + 1}": (i, i + 1) for i in range(4)}
    groups = {"G1": ("E1", "E2")}
    for invalid in [["G2"], ["G1", "E1"], ["G1", "G1"], ["G1", "E3", "E4"]]:
        with pytest.raises(Rejected, match="invalid_selection"):
            session.select_model(invalid, groups)


def test_joint_ranking_preserves_one_low_ranked_partner(story):
    from backend.joint import prioritize_group

    lines = ["陆桥按下测试按钮。"] + ["旁人在等待。"] * 6 + ["得分：九分。"]
    lines[0], lines[6] = lines[6], lines[0]
    text = "\n".join(lines)
    start = 0
    spans = []
    for line in lines:
        spans.append((start, start + len(line)))
        start += len(line) + 1
    hits = prioritize_group("陆桥", "陆桥测试得了几分？", text, spans)
    assert hits[:2] == spans[-2:]
    assert sorted(spans) == sorted(hits)
