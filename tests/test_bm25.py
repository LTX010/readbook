"""Retrieval tests with synthetic long-range evidence and moving read boundaries."""

import asyncio
import math

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.bm25 import K1, B, BM25Index
from backend.reading_agent.contracts import Span
from backend.storage import Store
from backend.text import Snapshot, TextIndex, sentences
from tests.agent.workflow import WorkflowStub


def search(index, cursor, term, question, **kwargs):
    prefix = index.prefix(Snapshot("book", 1, cursor))
    a = prefix.text.rindex(term)
    spans = prefix.candidates(Span(a, a + len(term)), question, **kwargs)
    assert len(set(spans)) == len(spans) <= kwargs.get("limit", 8)
    assert sum(b - a for a, b in spans) <= kwargs.get("budget", 2200)
    assert all(0 <= a < b <= cursor for a, b in spans)
    return [prefix.text[a:b] for a, b in spans]


def test_bm25_frequency_length_and_document_statistics():
    text = "山茶山茶。\n山茶。\n漫长的雨夜。\n"
    bm = BM25Index()
    bm.update(text, sentences)
    scores = bm.scores(text, ["山茶"])
    assert set(scores) == {0, 1}
    average = (5 + 3 + 6) / 3
    idf = math.log1p(1.5 / 2.5)
    for doc, tf, length in [(0, 2, 5), (1, 1, 3)]:
        expected = idf * tf * (1 + K1) / (tf + K1 * (1 - B + B * length / average))
        assert scores[doc] == pytest.approx(expected)
    assert scores[0] > scores[1]


def test_middle_chapter_beats_frequent_recent_mentions_and_short_headings():
    noise = "陈默又回到码头，向船工点头。\n" * 300
    answer = "陈默把灯塔的钥匙藏进木匣。"
    text = noise + "第八章 灯塔\n" + answer + "\n" + noise + "陈默又看见那座灯塔。"
    index = TextIndex(text, [0])
    result = search(index, len(text), "陈默", "陈默把灯塔的钥匙藏在哪里？", limit=1)
    assert result == [answer]


def test_independent_record_can_appear_far_from_selected_person():
    record = "航海日志写着离港时间为子夜。"
    text = record + "\n" + "海面起雾了。\n" * 600 + "老张推开了门。"
    assert record in search(
        TextIndex(text, [0]), len(text), "老张", "老张提过航海日志的离港时间吗？"
    )


def test_prefix_and_ranking_do_not_depend_on_suffix_even_after_rewind():
    visible = "林青想起水井边的风铃。\n" + "林青看见风铃。\n" * 12 + "林青走过水井。"
    question = "林青在水井旁见过什么风铃？"
    answers = []
    for suffix in ["\n风铃响了。" * 800, "\n林青跳进水井。" * 900]:
        index = TextIndex(visible + suffix, [0])
        start = search(index, len(visible), "林青", question, limit=2)
        search(index, len(index.text), "林青", question)
        assert start == search(index, len(visible), "林青", question, limit=2)
        answers.append(start)
    assert answers[0] == answers[1]


def test_incremental_index_agrees_with_fresh_segmentation_at_partial_lines():
    text = "刀放在柜上。\n\n他举起刀。随即又放下了刀。\n阿荷说：“刀上刻着青松。”\n刀锋不再明亮。"
    index = TextIndex(text, [0])
    for i in range(1, len(text) + 1):
        expected = search(TextIndex(text[:i], [0]), i, "刀", "刀上刻着什么？")
        assert search(index, i, "刀", "刀上刻着什么？") == expected
        if "青松" in text[:i] and "”" not in text[:i]:
            assert not any("青松" in quote for quote in expected)


def test_single_fact_uses_rarity_to_break_overlap_tie_without_citing_heading(tmp_path):
    store = Store(tmp_path, "rules")
    fact = "沈文负责修复星盘。"
    text = "【第八章 沈文的星盘】\n" + fact + "\n" + "沈文日常会在院中读书。\n" * 80
    try:
        key = store.add("book.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        a = text.rindex("沈文")
        result = asyncio.run(
            ReadingAgent(store).run(key, 1, Span(a, a + 2), "沈文的日常工作跟星盘有什么联系？")
        )
        assert [item["text"] for item in result["items"]] == [fact]
    finally:
        store.db.close()


def test_two_endpoint_question_preserves_both_equally_relevant_quotes(tmp_path):
    store = Store(tmp_path, "rules")
    lines = ["时雨把木牌送给程安。", "程安把木牌交给周巧。"]
    text = "\n".join(lines)
    try:
        key = store.add("story.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        start = text.index("木牌")
        result = asyncio.run(
            ReadingAgent(store).run(
                key, 1, Span(start, start + 2), "木牌经程安的手从谁那里转到了谁那里？"
            )
        )
        assert [item["text"] for item in result["items"]] == lines
    finally:
        store.db.close()


def test_local_and_model_paths_receive_distant_evidence_within_budget(tmp_path):
    store = Store(tmp_path, "rules")
    noise = "掌柜收起竹笛。\n" * 150
    fact = "竹笛是乔师傅制作的。"
    text = noise + fact + "\n" + noise
    key = store.add("book.txt", (text + "竹笛是后文人物制作的。").encode())["id"]
    a = text.rindex("竹笛")
    selection = Span(a, a + 2)

    class Model(WorkflowStub):
        async def analyze(self, payload):
            return {"support": [[k for k, quote in payload["evidence"].items() if quote == fact]]}

        async def reflect(self, payload):
            pool = payload["evidence"]
            assert len(pool) <= 8 and sum(map(len, pool.values())) <= 2200
            assert "后文人物" not in str(payload)
            eid = next(k for k, quote in pool.items() if quote == fact)
            return {"status": "EVIDENCE", "items": [{"id": eid, "kind": "QUOTE"}]}

    try:
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        for model in [None, Model()]:
            agent = ReadingAgent(store, model)
            result = asyncio.run(agent.run(key, 1, selection, "竹笛是谁制作的？"))
            assert result["fallback"] is None
            assert [item["text"] for item in result["items"]] == [fact]
        store.progress(key, Change(revision=1, cursor=len(noise), confirm=True))
        start = text.index("竹笛")
        early = asyncio.run(
            ReadingAgent(store).run(key, 2, Span(start, start + 2), "竹笛是谁制作的？")
        )
        assert early["status"] == "INSUFFICIENT" and not early["items"]
    finally:
        store.db.close()


def test_lazy_postings_extend_from_each_terms_own_last_line():
    calls = []

    class TracedText(str):
        def find(self, token, start=0):
            calls.append((token, start))
            return super().find(token, start)

    stable = "北岸传来钟声。\n" * 30
    bm = BM25Index()
    first = TracedText(stable + "灯塔亮了。")
    bm.update(first, sentences)
    assert bm.postings(first, "灯塔") == {30: 1}
    assert bm.postings(first, "雪") == {}
    # The previous partial last document disappears, then comes back longer.
    middle = TracedText(first + "“灯塔。")
    bm.update(middle, sentences)
    assert bm.postings(middle, "灯塔") == {}
    final = TracedText(middle + "”\n雪停了。\n")
    bm.update(final, sentences)
    calls.clear()
    assert bm.postings(final, "雪") == {31: 1}
    assert bm.postings(final, "灯塔") == {30: 2}
    assert min(start for _, start in calls) == len(stable)
    calls.clear()
    assert bm.postings(final, "雪") == {31: 1}
    assert calls == []
    assert bm.cached_size == 2
    bm.update(first, sentences)
    assert bm.postings(first, "雪") == {}
    assert bm.postings(first, "灯塔") == {30: 1}


def test_lru_posting_budget_survives_growth_and_eviction(monkeypatch):
    monkeypatch.setattr("backend.bm25.MAX_POSTINGS", 3)
    monkeypatch.setattr("backend.bm25.MAX_TERMS", 2)
    bm = BM25Index()
    text = "甲乙。\n甲丙。\n"
    bm.update(text, sentences)
    for term in ["甲", "乙", "甲", "丙"]:
        bm.postings(text, term)
    assert list(bm.cache) == ["甲", "丙"]
    text += "甲。\n甲。\n"
    bm.update(text, sentences)
    assert len(bm.postings(text, "甲")) == 4
    assert list(bm.cache) == ["丙"]
    assert bm.cached_size == 1
    bm.postings(text, "乙")
    bm.postings(text, "丁")
    assert list(bm.cache) == ["乙", "丁"]
    assert bm.cached_size == 1


@pytest.mark.parametrize("title", ["第二章 雪夜", "【第二章 雪夜】", "Chapter 2 Snow"])
def test_headings_are_not_evidence_and_stop_neighbour_expansion(title):
    first = "周青望向河面。"
    text = f"第一章 周青\n{first}\n{title}\n“九十元。”\n来人转身走开。"
    idx = TextIndex(text, [0, text.index(title)])
    assert search(idx, len(text), "周青", "周青报价多少？") == [first]
    assert not search(idx, len(text), title[:2], "这里发生了什么？")


def test_amount_reply_kept_beside_its_distant_source_in_small_budget():
    reply = "“三百元。”"
    source = "报价人沈青举起了红牌。"
    text = f"{reply}\n大厅安静下来。\n{source}\n" + "沈青走过大厅。\n" * 200
    idx = TextIndex(text, [0])
    q = "沈青报价多少？"
    assert search(idx, len(text), "沈青", q, limit=2) == [source, reply]
    assert search(idx, len(text), "沈青", q, limit=1) == [source]
    assert search(idx, len(text), "沈青", q, budget=len(source)) == [source]


def test_local_alias_and_global_record_compete_without_losing_the_anchor():
    distant = "灯塔守卫的值班时间是八点。"
    mention = "秦越接过了钥匙。"
    local = "新来的守卫九点值班。"
    text = (
        distant
        + "\n"
        + "雨一直下。\n" * 600
        + "第一章 交接\n"
        + mention
        + "\n第二章 新人\n"
        + local
    )
    idx = TextIndex(text, [0])
    q = "秦越这位灯塔守卫的值班时间是什么？"
    assert set(search(idx, len(text), "秦越", q)) == {mention, distant, local}
    assert mention in search(idx, len(text), "秦越", q, limit=2)


def test_damaged_quote_needs_visible_line_break_and_terminal_punctuation():
    quote = "钟叔说：“灯塔归码头管理。…"
    incomplete = "钟叔说：“灯塔归谁…"
    text = quote + "\n" + incomplete + "\n第二章 暴雨\n钟叔说：“明天才公开。”"
    idx = TextIndex(text, [0])
    q = "钟叔说灯塔由谁管理？"
    assert not search(idx, len(quote), "钟叔", q)
    assert search(idx, len(quote) + 1, "钟叔", q) == [quote]
    assert search(idx, text.index("第二章"), "钟叔", q) == [quote]
    assert sentences(text, 0, len(quote) + 1) == []
    search(idx, len(text), "钟叔", q)
    assert not search(idx, len(quote), "钟叔", q)


@pytest.mark.parametrize(
    "term,question,wrong,correct",
    [
        ("展柜", "展柜的门锁有什么用？", "展柜里有古董。", "展柜的门锁用来防盗。"),
        ("船闸", "船闸需要几级许可？", "船闸有五扇门。", "船闸需要三级许可。"),
    ],
)
def test_recovered_dialogue_does_not_establish_an_unrelated_attribute(
    tmp_path, term, question, wrong, correct
):
    store = Store(tmp_path, "rules")
    try:
        lead = f"主任说：“{wrong}…\n"
        text = lead + correct
        key = store.add("test.txt", text.encode())["id"]
        start = text.index(term)
        for revision, cursor in enumerate((len(lead), len(text), len(lead))):
            state = store.progress(key, Change(revision=revision, cursor=cursor, confirm=True))
            result = asyncio.run(
                ReadingAgent(store).run(
                    key, state["revision"], Span(start, start + len(term)), question
                )
            )
            expected = [correct] if cursor == len(text) else []
            assert [item["text"] for item in result["items"]] == expected
    finally:
        store.db.close()


def test_interleaved_snapshots_match_fresh_search_at_chapter_and_dialogue_boundaries():
    text = (
        "第一章 老街\n青鸟飞过。\n【第二章 青鸟】\n"
        "青鸟停下。它又飞了起来。\n「青鸟又回来了！…\n"
        "Chapter 3 Return\n青鸟带来一封信。\n"
    )
    idx = TextIndex(text, [0])
    start = text.index("青鸟")
    sel = Span(start, start + 2)
    cursors = list(range(start + 2, len(text) + 1))
    # Keep these snapshots alive together as a delayed planner might do.
    snapshots = [idx.prefix(Snapshot("book", n, n)) for n in cursors]
    for prefix in snapshots + snapshots[::-3] + snapshots[::4]:
        cursor = prefix.scope.cursor
        fresh = TextIndex(text[:cursor], [0]).prefix(prefix.scope)
        for q in ("青鸟带来了什么？", "青鸟飞到哪里？"):
            assert prefix.candidates(sel, q) == fresh.candidates(sel, q)
