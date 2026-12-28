"""Reopen the existing reader schema and check the repository boundary."""

import asyncio
from contextlib import closing

import pytest

from backend.api.schemas import Change
from backend.jobs import extract_job
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store
from backend.text import Problem


def test_reopen_recover_and_roll_back_fact_dependencies(tmp_path):
    body = "周柠把车票交给江岚。江岚转身离开。"
    edge = ("周柠", "GIVE", "江岚", 0, 10)
    store = Store(tmp_path, "v1-rules")
    with closing(store.db):
        key = store.add("station.txt", body.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(body), confirm=True))
        claimed = store.claim()
        assert claimed[:4] == (key, 1, 0, len(body))

    store = Store(tmp_path, "v1-rules", samples=True)
    with closing(store.db):
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert [book["id"] for book in store.books()] == [key]
        retry = store.claim()
        assert retry[:4] == claimed[:4] and claimed.token != retry.token
        store.finish(claimed, [edge])
        assert store.facts.lookup_scoped(store.visible(key, 1).scope, "周柠") == []
        store.finish(retry, [edge])
        assert store.facts.lookup_scoped(store.visible(key, 1).scope, "周柠") == [
            (*edge, len(body))
        ]
        # The quote fits at 10, but the extracting job used later text too.
        store.progress(key, Change(revision=1, cursor=10, confirm=True))
        assert store.facts.lookup_scoped(store.visible(key, 2).scope, "周柠") == []
        store.progress(key, Change(revision=2, cursor=len(body), confirm=True))
        assert store.facts.lookup_scoped(store.visible(key, 3).scope, "周柠") == [
            (*edge, len(body))
        ]

    changed = Store(tmp_path, "other-pipeline")
    with closing(changed.db):
        assert changed.facts.lookup_scoped(changed.visible(key, 3).scope, "周柠") == []
        changed.delete(key)
        assert changed.db.execute("SELECT count(*) FROM facts").fetchone()[0] == 0


def test_background_gets_only_the_claimed_block_and_returns_book_positions(tmp_path):
    first = "甲" * 1799 + "\n"
    last = "周柠把车票交给江岚。"
    store = Store(tmp_path, "scoped")
    with closing(store.db):
        key = store.add("test.txt", (first + last + "不可见。").encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(first + last), confirm=True))
        job = store.claim()
        assert job[2:4] == (len(first), len(first + last))

        class Block:
            async def extract(self, text, a, b):
                assert (text, a, b) == (last, 0, len(last))
                return [("周柠", "GIVE", "江岚", a, b)]

        expected = [("周柠", "GIVE", "江岚", len(first), len(first + last))]
        assert asyncio.run(extract_job(store, job, Block())) == expected
        assert asyncio.run(extract_job(store, job, None)) == expected


@pytest.mark.parametrize("change", ["rollback", "delete"])
def test_stale_background_analysis_stops_before_next_batch(tmp_path, monkeypatch, change):
    monkeypatch.delenv("SGLANG_BASE_URL", raising=False)
    text = "周柠把车票交给江岚。\n" * 40
    store = Store(tmp_path, "multi-batch")
    calls = []
    with closing(store.db):
        key = store.add("long.txt", (text + "禁止发送。").encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        job = store.claim()

        async def request(schema, prompt, data, tokens):
            calls.append(len(data))
            assert all("禁止发送" not in quote for quote in data.values())
            if change == "rollback":
                store.progress(key, Change(revision=1, cursor=0, confirm=True))
            else:
                store.delete(key)
            return schema(items=[])

        async def run():
            model = Model()
            model.request = request
            try:
                await extract_job(store, job, model)
            finally:
                await model.close()

        with pytest.raises(Problem) as error:
            asyncio.run(run())
        assert error.value.code == ("SCOPE_CHANGED" if change == "rollback" else "BOOK_NOT_FOUND")
        assert calls == [32]
        assert not store.db.execute("SELECT 1 FROM facts").fetchone()


def test_old_lookup_priorities_do_not_reorder_new_jobs(tmp_path):
    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = "甲" * 1799 + "\n" + "周柠回到了车站。"
        key = store.add("queue.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        # Older databases can carry a nonzero value from a previous query.
        with store.db:
            store.db.execute("UPDATE jobs SET priority=1 WHERE start=0")
        assert store.claim()[2:4] == (1800, len(text))
