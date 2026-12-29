"""Memory and raw search must agree on complete, unambiguous source statements."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.migrations.events import EVENT_VERSION
from backend.reading_agent.contracts import Span, ToolAction
from backend.reading_agent.memory import claim_context
from backend.reading_agent.memory.events import (
    InvalidEvent,
    QuoteIndex,
    actor_events,
    extract_events,
)
from backend.reading_agent.runtime.state import Session
from backend.storage import Store
from backend.text import chunks
from scripts.evidence_diagnostics import capture, reasons

RESCUE = "青禾救下云枝。"
LINK = "陆平的化名是青禾。"
WHO = "陆平救下了谁？"
FIRST = "钱雨把银铃交给韩宁。"
LAST = "银铃最近一次交给了谁？"
CHAIN = "银铃先后交给了谁？"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "0")
    db = Store(tmp_path, "rules")
    with closing(db.db):
        yield db


def move(store, key, cursor, ready=True):
    store.progress(key, Change(revision=store.meta(key)["revision"], cursor=cursor, confirm=True))
    if ready:
        while job := store.claim():
            store.finish(job, [])


def add(store, text, ready=True):
    key = store.add("临时.txt", text.encode())["id"]
    move(store, key, len(text), ready)
    return key


class Selector:
    ready = True

    def __init__(self, tool):
        self.tool = tool

    async def understand(self, data):
        return {
            "intent": "search",
            "goals": ["查原句"],
            "anchor": data["anchor"] or data["question"][:2],
        }

    async def act(self, data):
        return {"tool": self.tool}

    async def analyze(self, data):
        # Plain retrieval includes earlier transfers. Select the requested
        # latest record explicitly instead of accepting every candidate.
        ids = data["reading_order"]
        if data["question"] == LAST:
            ids = ids[-1:]
        return {"support": [ids]}

    async def reflect(self, data):
        if any(step["outcome"] == "conflict" for step in data["observations"]):
            if data["incomplete_context"]:
                assert not data["can_select"]
            else:
                assert RESCUE in data["evidence"].values() and LINK in data["evidence"].values()
                assert len(data["evidence"]) == 3
            return {"status": "CONFLICT"}
        if not data.get("joint_candidates"):
            return {"status": "INSUFFICIENT"}
        return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}


def ask(store, key, q=WHO, *, tool=None, selection=None):
    revision = store.meta(key)["revision"]
    model = Selector(tool) if tool else None
    result = asyncio.run(ReadingAgent(store, model).run(key, revision, selection, q))
    assert result["fallback"] is None
    assert result["engine"] == ("model" if model else "rules")
    prefix = store.visible(key, revision).text
    for item in result["items"]:
        assert item["end"] <= len(prefix)
        assert prefix[item["start"] : item["end"]] == item["text"]
    return [i["text"] for i in result["items"]]


@pytest.mark.parametrize("opening,closing", [("“", "”"), ("「", "」"), ("『", "』"), ('"', '"')])
@pytest.mark.parametrize("ready", [False, True])
def test_quoted_identity_crosses_lines_and_blocks(store, opening, closing, ready):
    gap = "远处响起了钟声。\n" * 250
    text = (
        RESCUE + "\n旅人说：" + opening + "这只是猜测。\n" + gap + LINK + "\n传闻而已。" + closing
    )
    assert len(list(chunks(text, len(text)))) > 1
    key = add(store, text, ready)
    for tool in (None, "search", "memory"):
        assert not ask(store, key, tool=tool)
    # Rewinding before the closing quotation cannot turn the inner line into a fact.
    move(store, key, text.index(LINK) + len(LINK), ready)
    assert not ask(store, key)
    assert not any(
        e.verb == "alias"
        for e in extract_events(text, text.index(LINK), text.index(LINK) + len(LINK))
    )


def test_closing_quote_restores_ordinary_narration(store):
    text = RESCUE + "\n旅人说：“传闻里有「不同说法」。\n陆平的化名是云烟。\n我没见过。”\n" + LINK
    key = add(store, text)
    assert ask(store, key) == [RESCUE, LINK]


@pytest.mark.parametrize(
    "denial",
    [
        "陆平否认青禾是自己的化名。",
        "陆平否认自己的化名是青禾。",
        "青禾并不是陆平的化名。",
        "陆平的化名不是青禾。",
        "陆平澄清自己并非青禾。",
        "陆平并不是青禾。",
    ],
)
def test_denial_blocks_only_the_derived_identity_and_rewinds(store, denial):
    prefix = RESCUE + "\n" + LINK
    text = prefix + "\n" + denial
    key = add(store, text)
    for tool in (None, "memory", "search"):
        assert not ask(store, key, tool=tool)
    assert ask(store, key, "青禾救下了谁？") == [RESCUE]
    move(store, key, len(prefix))
    assert ask(store, key) == [RESCUE, LINK]


@pytest.mark.parametrize(
    "tail", ["陆平否认自己迟到过。", "周桥否认青禾是自己的化名。", "陆平否认云烟是自己的化名。"]
)
def test_another_denial_is_not_this_identity(store, tail):
    key = add(store, f"{RESCUE}\n{LINK}\n{tail}")
    assert ask(store, key) == [RESCUE, LINK]


@pytest.mark.parametrize(
    "later",
    [
        "银铃被韩宁交给林成。",
        "银铃是被韩宁交给林成的。",
        "银铃由韩宁交给了林成。",
        "韩宁把银铃交给林成，转身离开了。",
        "上午九点，韩宁把银铃交给林成。",
        "随后，银铃被韩宁交给林成，众人散去。",
    ],
)
@pytest.mark.parametrize("ready", [False, True])
def test_later_delivery_keeps_the_entire_statement(store, later, ready):
    text = FIRST + "\n" + later
    key = add(store, text, ready)
    for tool in (None, "search", "memory") if ready else (None, "search"):
        assert ask(store, key, LAST, tool=tool) == [later]
        assert ask(store, key, CHAIN, tool=tool) == [FIRST, later]
    move(store, key, len(FIRST), ready)
    assert ask(store, key, LAST) == [FIRST]


@pytest.mark.parametrize(
    "line",
    [
        "银铃被交给林成。",
        "银铃被韩宁交给某人。",
        "银铃被另一位韩宁交给林成。",
        "此前，韩宁把银铃交给林成。",
        "韩宁把银铃交给林成，林成又把银铃交给姚春。",
    ],
)
def test_unknown_later_transfer_prevents_claiming_an_earlier_last(store, line):
    key = add(store, FIRST + "\n" + line)
    assert not ask(store, key, LAST)
    assert not ask(store, key, CHAIN)


@pytest.mark.parametrize(
    "line",
    [
        "据说，韩宁把银铃交给林成。",
        "韩宁把银铃交给林成了吗？",
        "银铃被韩宁交给林成的说法是假的。",
        "据说银铃被韩宁交给林成。",
        "韩宁把金铃交给林成，转身离开了。",
    ],
)
def test_rumour_or_different_item_does_not_replace_confirmed_transfer(store, line):
    key = add(store, FIRST + "\n" + line)
    assert ask(store, key, LAST) == [FIRST]


@pytest.mark.parametrize(
    "source",
    [
        "听说" + RESCUE,
        "第十章 " + RESCUE,
        "有人说：“\n" + RESCUE + "\n”",
        "如果此事为真，" + RESCUE,
    ],
)
def test_reject_tampered_row_cropped_to_an_affirmative_substring(store, source):
    text = LINK + "\n" + source
    pos = text.index(RESCUE)
    key = add(store, text)
    with store.db:
        store.db.execute(
            """INSERT INTO events SELECT book_id,pipeline,start,?,?,end,
            '青禾','救下','云枝','','QUOTE',event_version FROM jobs WHERE book_id=?""",
            (pos, pos + len(RESCUE), key),
        )
    prefix = store.visible(key, 1)
    with pytest.raises(InvalidEvent):
        actor_events(store.events, prefix, "青禾")
    session = Session(ReadingAgent(store).tools(key, 1, Span(0, 2)), WHO)
    step = session.execute(ToolAction(tool="memory"))
    assert step["outcome"] == "error" and not step["ids"]
    assert not ask(store, key)


@pytest.mark.parametrize(
    "when,ok",
    [
        ("上午八点", False),
        ("上午九点半", False),
        ("上午九点四十分", True),
        ("下午一点", True),
        ("次日上午八点", True),
        ("08:30", False),
        ("09:31", True),
    ],
)
def test_explicit_chronology_overrides_mention_order(store, when, ok):
    last = f"{when}，银铃被韩宁交给林成。"
    key = add(store, f"上午九点半，{FIRST}\n{last}")
    assert ask(store, key, LAST) == ([last] if ok else [])


def test_quote_checkpoints_are_prefix_local_and_reusable_in_reverse_order(monkeypatch):
    gap = "旅客散去。\n" * 850
    text = RESCUE + "\n旅人说：“\n" + gap + LINK + "\n" + gap + "传闻罢了。”\n" + FIRST
    index = QuoteIndex()
    actual_advance = claim_context._advance
    scanned = []

    def measure(text, start, end, state):
        scanned.append((start, end))
        return actual_advance(text, start, end, state)

    monkeypatch.setattr(claim_context, "_advance", measure)
    cutoff = text.index(LINK) + len(LINK)
    assert not list(extract_events(text, text.index(LINK), cutoff, quotes=index))
    assert all(end <= cutoff for _, end in scanned)
    ranges = list(chunks(text, len(text)))
    result = [
        e for start, end in reversed(ranges) for e in extract_events(text, start, end, quotes=index)
    ]
    assert [text[e.start : e.end] for e in result] == [FIRST, RESCUE]
    assert (
        len([a for a, b in scanned if b - a == claim_context.PAGE])
        == text.index(FIRST) // claim_context.PAGE
    )
    scanned.clear()
    assert not list(extract_events(text, text.index(LINK), cutoff, quotes=index))
    assert all(end <= cutoff for _, end in scanned)
    other = text.replace("“", " ")
    clean = list(extract_events(other, other.index(LINK), cutoff, quotes=index))
    assert len(clean) == 1 and clean[0].verb == "alias" and clean[0].max_input_end == cutoff


def test_stale_extraction_version_cannot_hide_later_delivery(store):
    later = "银铃被韩宁交给林成。"
    text = FIRST + "\n" + later
    key = add(store, text)
    with store.db:
        store.db.execute("DELETE FROM events WHERE start>0")
        for table in ("events", "jobs"):
            store.db.execute(f"UPDATE {table} SET event_version=?", (EVENT_VERSION - 1,))
    assert not store.events_ready(store.visible(key, 1).scope)
    assert ask(store, key, LAST) == [later]
    assert store.backfill_events() and not store.backfill_events()
    assert ask(store, key, LAST) == [later]


def test_forged_tone_does_not_become_a_confirmed_action(store):
    key = add(store, RESCUE + "\n" + LINK)
    with store.db:
        store.db.execute(
            "UPDATE events SET kind='REPORTED' WHERE start=0 AND event_version=?",
            (EVENT_VERSION,),
        )
    with pytest.raises(InvalidEvent):
        actor_events(store.events, store.visible(key, 1), "青禾")
    assert not ask(store, key)


@pytest.mark.parametrize("suffix", ["\n纯属传闻。”", "\n另外一段尚未读到的文字。"])
def test_a_quoted_action_cannot_be_linked_to_a_real_identity(store, suffix):
    prefix = LINK + "\n店主说：“听说\n" + RESCUE
    key = store.add("临时.txt", (prefix + suffix).encode())["id"]
    move(store, key, len(prefix))
    for tool in (None, "memory", "search"):
        assert not ask(store, key, tool=tool)
    assert not list(store.events(store.visible(key, 1), "云枝"))


@pytest.mark.parametrize("tool", ["memory", "search"])
def test_invalid_event_stops_before_model_analysis(store, tool):
    key = add(store, RESCUE + "\n" + LINK)
    with store.db:
        store.db.execute(
            "UPDATE events SET kind='REPORTED' WHERE start=0 AND event_version=?", (EVENT_VERSION,)
        )
    agent = ReadingAgent(store, Selector(tool))
    result = asyncio.run(agent.run(key, 1, None, WHO))
    assert not result["fallback"] and result["engine"] == "model"
    if tool == "memory":
        assert not result["items"] and "analyze" not in result["tools"]
    else:
        # A fresh literal search is independently grounded and never reads the damaged row.
        assert [q["text"] for q in result["items"]] == [RESCUE, LINK]


def test_incomplete_memory_conflict_cannot_authorize_a_one_sided_answer(store, monkeypatch):
    key = add(store, RESCUE + "\n" + LINK + "\n陆平否认青禾是自己的化名。")
    # The first step reserves half of the quote budget for follow-ups.
    monkeypatch.setattr("backend.reading_agent.guardrails.budget.MAX_QUOTES", 2)

    class Partial(Selector):
        async def reflect(self, data):
            assert data["incomplete_context"] and not data["can_select"]
            return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

    result = asyncio.run(ReadingAgent(store, Partial("memory")).run(key, 1, None, WHO))
    assert "reflect" in result["tools"] and not result["items"] and not result["fallback"]


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("overflow", [False, True])
def test_replan_must_recover_all_conflict_passages(store, monkeypatch, selected, overflow):
    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "1")
    lines = [
        "此前，钱雨把银铃交给韩宁。",
        "上午九点，韩宁把银铃交给周山。",
        "上午十点，周山把银铃交给陆平。",
        "上午十一点，陆平把银铃交给林成。",
        "下午两点，林成把银铃交给姚春。",
    ]
    if overflow:
        lines.extend(
            [
                "姚春把银铃交给许林。",
                "许林把银铃交给江山。",
                "江山把银铃交给杨海。",
                "杨海把银铃交给张明。",
            ]
        )
    text = "\n".join(lines)
    start = text.index("银铃")
    selection = Span(start, start + 2) if selected else None
    key = add(store, text)

    class Recheck(Selector):
        async def act(self, data):
            return {"tool": "search" if data["observations"] else "memory"}

        async def analyze(self, data):
            return {"support": [["E5"] if "E5" in data["evidence"] else []]}

        async def reflect(self, data):
            if data["can_replan"]:
                assert len(data["evidence"]) == 4 and data["incomplete_context"]
                assert not data["can_select"]
                return {
                    "status": "REPLAN",
                    "gap": "missing_link",
                    "need": "核实交接顺序",
                    "missing_goal": 1,
                }
            assert len(data["evidence"]) == (8 if overflow else 5)
            assert data["incomplete_context"] is overflow
            if overflow:
                assert not data["can_select"]
                return {"status": "INSUFFICIENT"}
            assert data["can_select"]
            return {"status": "EVIDENCE", "items": [{"id": "E5", "kind": "QUOTE"}]}

    with capture() as trace:
        out = asyncio.run(ReadingAgent(store, Recheck("memory")).run(key, 1, selection, LAST))
    trace.finish(out)
    assert ("incomplete_context" in reasons(trace, "mock", [], True, None)) is overflow
    assert [s["tool"] for s in out["steps"]] == ["memory", "search"]
    assert [q["text"] for q in out["items"]] == ([] if overflow else [lines[4]])
