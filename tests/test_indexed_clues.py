"""Only visible, complete passages may join clues from a long book."""

import asyncio

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.tasks.question import question_subject
from backend.reading_agent.tools.search import ReadingTools
from backend.storage import Store
from backend.text import Snapshot, TextIndex


def ask(db, key, revision, prompt, anchor=None):
    return asyncio.run(ReadingAgent(db).run(key, revision, anchor, prompt))


@pytest.mark.parametrize("suffix", ["陈河把铜牌交给苏米。", "苏米从未见过铜牌。"])
def test_direct_lookup_finds_middle_cooccurrence_and_forgets_on_rollback(tmp_path, suffix):
    noise = "渡口陈列着铜牌。\n钟岭把雨衣交给苏米。\n" * 500
    passage = "温柏把铜牌交给苏米。"
    earlier = noise + "第七章 大风\n"
    full = earlier + passage + "\n第一百七十章 天晴\n" + noise
    question = "谁把铜牌交给苏米？"
    db = Store(tmp_path, "rules")
    try:
        key = db.add("river.txt", (full + suffix).encode())["id"]
        for rev, cursor in enumerate([len(earlier), len(full), len(earlier), len(full)]):
            db.progress(key, Change(revision=rev, cursor=cursor, confirm=True))
            answer = ask(db, key, rev + 1, question)
            expected = [passage] if cursor == len(full) else []
            assert [item["text"] for item in answer["items"]] == expected
            if expected:
                assert answer["items"][0]["start"] == len(earlier)
            else:
                assert answer["status"] == "INSUFFICIENT"
    finally:
        db.db.close()


@pytest.mark.parametrize("noise", ["温柏看见铜牌，随后把木牌交给苏米。", "温柏把铜牌交给谁？"])
def test_rare_transfer_in_middle_without_background_extraction(tmp_path, noise):
    # The same actor and item occur together frequently, but with another action.
    noise = (noise + "\n") * 90
    record = "温柏把铜牌交给林青。河岸上还有一只旧木船，船上的人都已经离开。"
    text = noise + "第五章 夜班\n" + record + "\n第三百章 远航\n" + noise
    db = Store(tmp_path, "offline")
    try:
        key = db.add("tower.txt", text.encode())["id"]
        db.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        pos = text.rindex("温柏")
        answer = ask(db, key, 1, "温柏把铜牌交给谁？", Span(pos, pos + 2))
        assert [i["text"] for i in answer["items"]] == [record]
    finally:
        db.db.close()


def test_independent_records_across_chapters_keep_anchor_and_exclude_headings():
    first = "航海日志记下离港时间为上午八点。"
    second = "巡查记录将靠岸时间记为晚上七点。"
    anchor = "秦舟收好行囊。"
    noise = "街上灯火通明。\n" * 600
    text = f"第一章 码头\n{first}\n{noise}第二章 靠岸时间与离港时间\n{second}\n{noise}{anchor}"
    prefix = TextIndex(text, [0]).prefix(Snapshot("story", 0, len(text)))
    start = text.rindex("秦舟")
    sel = Span(start, start + 2)
    spans = prefix.candidates(sel, "秦舟查阅航海日志的离港时间与巡查记录的靠岸时间？", limit=3)
    assert {text[a:b] for a, b in spans} == {first, second, anchor}


def test_unbound_clues_do_not_merge_across_lines_or_complete_a_fragment():
    text = "第一章 谁把铜牌交给苏米\n铜牌落在地上。\n林青把木牌交给苏米。\n温柏把铜牌交给苏米"
    idx = TextIndex(text, [0])
    prefix = idx.prefix(Snapshot("book", 1, len(text)))
    tools = ReadingTools(prefix, None, None)
    assert tools.search("谁把铜牌交给苏米？") == []
    assert tools.search("谁把铜牌交给苏米？", limit=0) == []
    assert tools.search("谁把铜牌交给苏米？", budget=2) == []


@pytest.mark.parametrize(
    "question,subject",
    [
        ("守备队遵循的规则是什么？", "守备队"),
        ("这几个岛屿为什么被合称为双月岛？", "双月岛"),
        ("石寨中工匠遗留的铭牌有什么用？", "石寨"),
        ("李洛这位船长的名字是谁取的？", "李洛"),
        ("旋身步练到最高层有什么变化？", "旋身步"),
    ],
)
def test_question_anchor_does_not_absorb_the_action_or_descriptor(question, subject):
    assert question_subject(question) == subject


def test_distant_reason_must_explain_the_naming_and_not_a_later_event(tmp_path):
    naming = "两座岛的轮廓都像弯月，因此被合称为双月岛。"
    distractor = "这几个岛屿因为停航，因此双月岛的客人都回了家。"
    question = "这几个岛屿为什么被合称为双月岛？"
    db = Store(tmp_path, "rules")
    try:
        for intro, expected in [("", []), (naming, [naming])]:
            text = intro + "\n" + "潮水涨了。\n" * 800 + distractor
            key = db.add("islands.txt", text.encode())["id"]
            db.progress(key, Change(revision=0, cursor=len(text), confirm=True))
            result = ask(db, key, 1, question)
            assert [item["text"] for item in result["items"]] == expected
    finally:
        db.db.close()
