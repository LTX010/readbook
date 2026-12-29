"""Check the workflow protocol and joint evidence on small independent stories."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import EvidenceGroup, Rejected, Span, ToolAction
from backend.reading_agent.evidence.checks.joint import linked_answer, prioritize_group
from backend.reading_agent.evidence.coverage import review_candidates
from backend.reading_agent.guardrails.budget import MAX_CHARS, MAX_QUOTES
from backend.reading_agent.runtime.state import Session
from backend.storage import Store
from tests.agent.workflow import WorkflowStub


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
    action = ToolAction.model_validate_json('{"tool":"previous","source":null,"term":" 陆桥 "}')
    assert session.execute(action)["ids"] == []
    with pytest.raises(Rejected, match="duplicate"):
        session.execute(ToolAction(tool="previous"))


def test_followup_must_occur_in_the_specified_source(story):
    text = "时雨把信交给程安。\n程安见到了余青。"
    session, _ = story(text, "时雨", "时雨把信交给谁？")
    session.execute(ToolAction(tool="relations", term="时雨"))
    valid = ToolAction(tool="first", source=" e1 ", term=" 程安 ")
    assert session.resolve(valid).term == "程安"
    for source, term in [("", "程安"), ("E8", "时雨"), ("E1", "余青"), ("E1", ""), ("E1", "程 安")]:
        with pytest.raises(Rejected, match="invalid_action"):
            session.resolve(ToolAction(tool="search", source=source, term=term))


@pytest.mark.parametrize("take", ["all", "group", "first", "second", "none"])
def test_evidence_group_is_a_hint_not_permission_to_append(story, take):
    lines = ["“浮云的真名叫什么？”", "“他叫做林澄。”"]
    _, run = story("\n".join(lines), "浮云", "浮云的真名叫什么？")
    actions = iter([{"tool": "search", "term": "浮云"}, {"tool": "finish"}])

    async def act(data):
        return next(actions)

    async def reflect(data):
        assert len(data["joint_candidates"]) == 1
        ids = data["joint_candidates"]["G1"]
        assert data["selectable_ids"] == ["G1", "E1", "E2"]
        assert [data["evidence"][i] for i in ids] == lines
        assert data["reading_order"] == ids
        selection = {"all": ids, "group": ["G1"], "first": ids[:1], "second": ids[1:], "none": []}[
            take
        ]
        return {
            "status": "EVIDENCE" if selection else "INSUFFICIENT",
            "items": [{"id": i, "kind": "QUOTE"} for i in selection],
        }

    result = run(WorkflowStub(act=act, reflect=reflect, steps=3))
    assert result["engine"] == "model" and result["fallback"] is None
    assert [i["text"] for i in result["items"]] == (lines if take in ("all", "group") else [])


@pytest.mark.parametrize("term", [None, Span(0, 2)])
@pytest.mark.parametrize("use_model", [False, True])
@pytest.mark.parametrize("is_requirement", [True, False])
def test_score_requirement_cannot_become_a_measurement(tmp_path, term, use_model, is_requirement):
    lines = ["林川按下测试按钮。", "得分：九分才能过关。" if is_requirement else "得分：九分。"]
    body = "\n".join(lines)
    store = Store(tmp_path, "rules")
    try:
        key = store.add("成绩.txt", body.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(body), confirm=True))

        async def reflect(data):
            assert set(data["evidence"].values()) == set(lines)
            if is_requirement:
                return {"status": "INSUFFICIENT"}
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}

        model = WorkflowStub(reflect=reflect, anchor="林川") if use_model else None
        result = asyncio.run(ReadingAgent(store, model).run(key, 1, term, "林川测试得了几分？"))
        assert result["fallback"] is None
        assert result["engine"] == ("model" if use_model else "rules")
        assert [i["text"] for i in result["items"]] == ([] if is_requirement else lines)
        if is_requirement:
            assert result["status"] == "INSUFFICIENT" and "select" not in result["tools"]
    finally:
        store.db.close()


def test_group_uses_original_order_and_cannot_see_unread_reply(story):
    a, b = "赵青按下测试按钮。", "读数：八分。"
    text = a + "\n" + b
    q = "赵青测试得了几分？"
    session, _ = story(text, "赵青", q)
    session.register_evidence(
        [(len(a) + 1, len(text)), (0, len(a))],
        cursor=len(text),
        count=2,
        budget=len(text),
        action=ToolAction(tool="search"),
        text=text,
    )
    session.coverage = review_candidates(session)
    payload = session.payload()
    assert payload["joint_candidates"] == [["E2", "E1"]]
    assert payload["reading_order"] == ["E2", "E1"]
    before, _ = story(text, "赵青", q, cursor=len(a))
    before.execute(ToolAction(tool="search"))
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
    session.execute(ToolAction(tool="search"))
    assert session.payload()["joint_candidates"] == []
    assert run(None)["status"] == "INSUFFICIENT"

    async def reflect(data):
        ids = data["evidence"]
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

    async def analyze(data):
        assert all(line in text for line in data["evidence"].values())
        return {"support": [[]]}

    model = WorkflowStub(reflect=reflect)
    model.analyze = analyze
    result = run(model)
    assert result["engine"] == "model" and result["status"] == "INSUFFICIENT"


def test_direct_measurement_is_still_evidence(story):
    _, run = story("赵青测试得了九分。", "赵青", "赵青测试得了几分？")
    assert run(None)["status"] == "RAW_ONLY"


def test_plain_search_preserves_followup_budget(story):
    text = "\n".join(f"秋水在第{i}天收到了来信。" for i in range(15))
    session, _ = story(text, "秋水", "秋水收到了什么？")
    session.execute(ToolAction(tool="search"))
    assert 0 < len(session.spans) <= MAX_QUOTES - 2
    assert session.chars <= MAX_CHARS * 3 // 4
    assert session.remaining > 0


def test_repeated_search_closes_corrections_and_allows_refusal(story):
    _, run = story("余青是裁缝。", "余青", "余青是什么人？")
    actions = iter([{"tool": "search"}, {"tool": "search", "term": "余青"}])

    async def act(payload):
        return next(actions)

    async def refuse(data):
        assert not data["can_replan"]
        return {"status": "INSUFFICIENT"}

    out = run(WorkflowStub(act=act, reflect=refuse, steps=2))
    assert out["engine"] == "model" and out["fallback"] is None
    assert len(out["steps"]) == 1
    assert out["tools"].count("search") == 1 and "select" not in out["tools"]
    assert out["status"] == "INSUFFICIENT" and out["items"] == []


def test_unknown_overlapping_and_oversized_groups_are_rejected(story):
    session, _ = story("星火是化名。", "星火", "星火是谁？")
    session.spans = {f"E{i + 1}": (i, i + 1) for i in range(4)}
    groups = {"G1": EvidenceGroup(("E1", "E2"))}
    for invalid in [["G2"], ["G1", "E1"], ["G1", "G1"], ["G1", "E3", "E4"]]:
        with pytest.raises(Rejected, match="invalid_selection"):
            session.expand_selection(invalid, groups)


def test_joint_ranking_preserves_one_low_ranked_partner(story):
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
