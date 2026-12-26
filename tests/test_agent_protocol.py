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
