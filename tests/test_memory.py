"""Progress-scoped event recall across snapshots, workers and model selections."""

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent, Span
from backend.main import Change, create_app
from backend.memory import recall
from backend.rules import literal_links
from backend.storage import Store
from backend.text import Problem, sentences

FIRST = "周岚把银钥匙交给林越。"
SECOND = "林越把银钥匙交给许芒。"
THIRD = "许芒把银钥匙交给石宁。"
INTRO = f"第一章 渡口\n{FIRST}\n"
MIDDLE = f"第二章 夜航\n林越把铜钥匙交给方舟。\n{SECOND}\n"
STORY = INTRO + MIDDLE + f"第三章 灯塔\n{THIRD}\n"
LAST = "银钥匙最近一次交给了谁？"
CHAIN = "银钥匙先后交给了谁？"
RESCUE = "白帆救下唐梨。"
RUMOR = "听说白帆是许芒。"
REVEAL = "许芒的化名是白帆。"
LEAD = f"第一章 海边\n{RESCUE}\n第二章 传言\n{RUMOR}\n"
NAMES = LEAD + f"第三章 归来\n{REVEAL}"
WHO = "许芒救下了谁？"
GAP = "岸边起雾了。\n" * 480


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path, "rules")
    try:
        yield store
    finally:
        store.db.close()


def advance(db, key, cursor):
    revision = db.meta(key)["revision"]
    return db.progress(key, Change(revision=revision, cursor=cursor, confirm=True))["revision"]


def finish(db, job):
    key, _, a, b = job
    text = db.index(key).text
    db.finish(job, list(literal_links(text, sentences(text, a, b))))


def complete(db):
    while job := db.claim():
        finish(db, job)


def add(db, text, *, cursor=None):
    key = db.add("海边.txt", text.encode())["id"]
    advance(db, key, len(text) if cursor is None else cursor)
    return key


def ask(db, key, question, *, anchor=None, model=None):
    revision = db.meta(key)["revision"]
    selected = None
    if anchor:
        start = db.visible(key, revision).text.rindex(anchor)
        selected = Span(start, start + len(anchor))
    result = asyncio.run(ReadingAgent(db, model).run(key, revision, selected, question))
    prefix = db.visible(key, revision).text
    for item in result["items"]:
        assert 0 <= item["start"] < item["end"] <= len(prefix)
        assert item["text"] == prefix[item["start"] : item["end"]]
        assert item["kind"] == "QUOTE"
    return [item["text"] for item in result["items"]]


def test_chapter_progress_restart_and_rewind(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        key = client.post("/api/books", files={"file": ("海边.txt", STORY.encode())}).json()["id"]
        path = f"/api/books/{key}"
        response = client.patch(
            path + "/progress", json={"revision": 0, "view_offset": len(STORY) - 1}
        )
        assert response.json()["cursor"] == 0
        for n, expected in enumerate((FIRST, SECOND, THIRD), 1):
            update = client.patch(path + "/progress", json={"revision": n - 1, "auto_chapter": n})
            assert update.json()["revision"] == n
            result = client.post(path + "/ask", json={"revision": n, "question": LAST}).json()
            assert [q["text"] for q in result["items"]] == [expected]
            assert result["steps"] == [{"tool": "memory", "source": "", "ids": ["E1"]}]
    db = Store(tmp_path, "v1-rules")
    try:
        complete(db)
        assert db.db.execute("SELECT count(*) FROM events").fetchone()[0] == 4
        db.db.close()
        db = Store(tmp_path, "v1-rules")
        assert db.claim() is None and not db.backfill_events()
        with monkeypatch.context() as patch:
            patch.setattr("backend.storage.extract_events", lambda *args: pytest.fail("reindexed"))
            assert ask(db, key, LAST) == [THIRD]
            assert ask(db, key, CHAIN) == [FIRST, SECOND, THIRD]
            assert ask(db, key, "最近一次交给了谁？", anchor="银钥匙") == [THIRD]
            assert ask(db, key, "它先后交给了谁？", anchor="银钥匙") == [FIRST, SECOND, THIRD]
            assert ask(db, key, "上次在哪提到？", anchor="银钥匙") == [SECOND]
        advance(db, key, len(INTRO))
        assert ask(db, key, LAST) == [FIRST]
        assert not ask(db, key, CHAIN)
        advance(db, key, len(STORY))
        assert ask(db, key, CHAIN) == [FIRST, SECOND, THIRD]
        complete(db)
        assert db.db.execute("SELECT count(*) FROM events").fetchone()[0] == 4
    finally:
        db.db.close()


def test_reveal_joins_only_at_the_correct_checkpoint(db):
    text = LEAD + GAP + REVEAL
    key = add(db, text, cursor=len(LEAD))
    for cursor in (len(LEAD), len(text) - 1, len(text), len(LEAD), len(text)):
        rev = advance(db, key, cursor)
        complete(db)
        expected = [RESCUE, REVEAL] if cursor == len(text) else []
        assert ask(db, key, WHO) == expected
        assert ask(db, key, "她救下了谁？", anchor="许芒") == expected
        assert ask(db, key, "白帆救下了谁？") == [RESCUE]
        visible = db.visible(key, rev)
        assert all(e.max_input_end <= cursor for e in db.events(visible, "许芒"))
        if expected:
            assert [visible.text[a:b] for a, b in recall(db, visible, WHO, "")] == expected


@pytest.mark.parametrize(
    "tail",
    [
        "另一个白帆是木匠。",
        "同名的许芒住在海边。",
        "秦舟的化名是白帆。",
        "许芒的化名是小鱼。",
        "许芒的化名不是白帆。",
        "白帆救下陈晨。",
    ],
)
def test_namesakes_and_conflicts_prevent_identity_joins(db, tail):
    key = add(db, NAMES + "\n" + GAP + tail)
    assert not ask(db, key, WHO)
    complete(db)
    assert not ask(db, key, WHO)
    advance(db, key, len(NAMES))
    assert ask(db, key, WHO) == [RESCUE, REVEAL]


@pytest.mark.parametrize(
    "reveal",
    [
        "据说许芒的化名是白帆。",
        "许芒的化名也许是白帆。",
        "酒客低声说：“我只是猜测。许芒的化名是白帆。”",
        "许芒的化名是白帆？",
        "许芒自称白帆。",
        "许芒的化名并非白帆。",
        "许芒的化名是白帆",
        "第十章 许芒的化名是白帆。",
    ],
)
def test_only_explicit_revelations_link_actions(db, reveal):
    key = add(db, LEAD + reveal)
    complete(db)
    assert not ask(db, key, WHO)


@pytest.mark.parametrize(
    ("action", "question"),
    [
        ("白帆与宋雨同行。", "许芒与谁同行？"),
        ("白帆把手稿交给苏禾。", "许芒把手稿交给谁？"),
        ("白帆帮助苏禾。", "许芒帮助了谁？"),
    ],
)
def test_reverse_identity_and_other_actions(db, action, question):
    identity = "白帆的真名是许芒。"
    key = add(db, identity + "\n" + GAP + action)
    complete(db)
    assert ask(db, key, question) == [identity, action]
    assert not ask(db, key, WHO)


def test_cross_book_pipeline_reset_and_delete(db, tmp_path):
    first = add(db, NAMES)
    second = add(db, LEAD)
    complete(db)
    assert ask(db, first, WHO) == [RESCUE, REVEAL]
    assert not ask(db, second, WHO)
    separate = Store(tmp_path, "different")
    try:
        assert (
            separate.db.execute(
                "SELECT count(*) FROM events WHERE pipeline='different'"
            ).fetchone()[0]
            == 0
        )
        assert ask(separate, first, WHO) == [RESCUE, REVEAL]
        complete(separate)
        assert not ask(separate, second, WHO)
    finally:
        separate.db.close()
    advance(db, first, 0)
    assert not ask(db, first, WHO)
    db.delete(first)
    assert not db.db.execute("SELECT 1 FROM events WHERE book_id=?", (first,)).fetchone()
    assert not db.db.execute("PRAGMA foreign_key_check").fetchall()
    replacement = add(db, LEAD)
    assert replacement != first
    assert not ask(db, replacement, WHO)


def test_out_of_order_repeated_and_stale_jobs(db):
    text = INTRO + GAP + MIDDLE + GAP + THIRD
    key = add(db, text)
    jobs = []
    while job := db.claim():
        jobs.append(job)
    assert len(jobs) >= 3
    for job in jobs[::2] + jobs[1::2]:
        finish(db, job)
        finish(db, job)
        assert ask(db, key, CHAIN) == [FIRST, SECOND, THIRD]
    assert db.db.execute("SELECT count(*) FROM events").fetchone()[0] == 4
    advance(db, key, len(INTRO))
    for job in jobs:
        finish(db, job)
    assert not db.db.execute("SELECT 1 FROM events WHERE max_input_end>?", (len(INTRO),)).fetchone()
    assert ask(db, key, LAST) == [FIRST]


def test_no_partial_chain_current_ownership_or_forged_event(db):
    key = add(db, STORY)
    complete(db)
    assert not ask(db, key, "银钥匙现在在谁手里？")
    db.db.execute("UPDATE events SET object='丁勇' WHERE object='石宁'")
    assert not ask(db, key, LAST)
    assert not ask(db, key, CHAIN)
    broken = add(db, FIRST + "\n" + THIRD)
    assert not ask(db, broken, CHAIN)
    long = add(db, STORY + "石宁把银钥匙还给周岚。")
    assert not ask(db, long, CHAIN)


def test_upgrade_only_backfills_local_index(tmp_path):
    store = Store(tmp_path, "rules")
    key = add(store, NAMES)
    complete(store)
    store.db.close()
    with sqlite3.connect(tmp_path / "reader.sqlite") as old:
        old.executescript(
            "DROP TABLE events; DROP INDEX pending_events;"
            "ALTER TABLE jobs DROP COLUMN events_ready; PRAGMA user_version=1;"
        )
    old.close()
    db = Store(tmp_path, "rules")
    try:
        assert db.claim() is None
        assert ask(db, key, WHO) == [RESCUE, REVEAL]
        assert db.backfill_events() and not db.backfill_events()
        assert ask(db, key, WHO) == [RESCUE, REVEAL]
        assert db.analysis(key, 1) == {"total": 1, "done": 1, "failed": 0}
    finally:
        db.db.close()


def choice(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": eid, "kind": "QUOTE"} for eid in ids],
    }


@pytest.mark.parametrize("selection", [("G1",), ("E1", "E2"), ("E1",), ("E2",), ()])
def test_memory_needs_explicit_model_selection_and_prefix_invariance(db, selection):
    sent = []

    async def choose(payload):
        sent.append(payload)
        assert list(payload["evidence"].values()) == [RESCUE, REVEAL]
        assert payload["joint_candidates"] == {"G1": ["E1", "E2"]}
        return choice(*selection)

    model = SimpleNamespace(ready=True, choose=choose)
    for suffix in ("同名的白帆出现了。", "许芒的化名是果儿。"):
        key = add(db, NAMES + "\n" + suffix, cursor=len(NAMES))
        complete(db)
        expected = [RESCUE, REVEAL] if selection in [("G1",), ("E1", "E2")] else []
        assert ask(db, key, WHO, model=model) == expected
    assert len(sent) == 2 and sent[0] == sent[1]


def test_model_rollback_rejects_late_selection_and_clears_dependency(db):
    key = add(db, NAMES)
    complete(db)

    async def late(payload):
        assert REVEAL in payload["evidence"].values()
        advance(db, key, len(LEAD))
        return choice("G1")

    with pytest.raises(Problem) as error:
        ask(db, key, WHO, model=SimpleNamespace(ready=True, choose=late))
    assert error.value.status == 409

    async def after(payload):
        assert REVEAL not in str(payload)
        return choice()

    assert not ask(db, key, WHO, model=SimpleNamespace(ready=True, choose=after))


def test_counts_and_explicit_namesakes_are_distinct(db):
    context = "村里招了两个学徒，大的叫秦雪，小的叫向芸。\n周健与秦雪同行。"
    key = add(db, context)
    complete(db)
    assert ask(db, key, "秦雪和谁同行？", anchor="秦雪") == ["周健与秦雪同行。"]
    for signal in ("同名的林越住在南城。", "村里有两个林越。"):
        key = add(db, FIRST + "\n" + GAP + signal + "\n" + SECOND)
        assert not ask(db, key, CHAIN)
        complete(db)
        assert not ask(db, key, CHAIN)


def test_temporal_adverbs_and_requested_action(db):
    second = "林越随后又把银钥匙转交给许芒。"
    third = "后来，许芒把银钥匙交给石宁。"
    key = add(db, FIRST + second + third)
    complete(db)
    assert ask(db, key, "请问，银钥匙先后交给了哪些人？") == [FIRST, second, third]
    assert ask(db, key, LAST) == [third]
    assert not ask(db, key, "银钥匙最近一次借给了谁？")


def test_old_worker_cannot_overwrite_new_attempt_at_same_read_position(db):
    key = add(db, NAMES)
    previous = db.claim()
    advance(db, key, 0)
    advance(db, key, len(NAMES))
    current = db.claim()
    finish(db, previous)
    assert not db.db.execute("SELECT 1 FROM events").fetchone()
    assert db.analysis(key, current[1])["done"] == 0
    finish(db, current)
    assert ask(db, key, WHO) == [RESCUE, REVEAL]


def test_memory_uses_only_one_selection_and_keeps_local_timeout_fallback(db):
    key = add(db, STORY)
    complete(db)
    calls = []

    async def choose(payload):
        calls.append(payload)
        assert list(payload["evidence"].values()) == [FIRST, SECOND, THIRD]
        if len(calls) == 1:
            return choice("E1", "E3")
        raise TimeoutError

    model = SimpleNamespace(ready=True, choose=choose)
    assert not ask(db, key, CHAIN, model=model)
    result = asyncio.run(ReadingAgent(db, model).run(key, 1, None, CHAIN))
    assert result["engine"] == "rules" and result["fallback"] == "timeout"
    assert [item["text"] for item in result["items"]] == [FIRST, SECOND, THIRD]
    advance(db, key, len(INTRO))
    assert not ask(db, key, CHAIN, model=model)
    assert len(calls) == 2
