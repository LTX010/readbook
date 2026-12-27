"""Reopen the existing reader schema and check the repository boundary."""

from contextlib import closing

from backend.api.schemas import Change
from backend.storage import Store


def test_reopen_recover_and_roll_back_fact_dependencies(tmp_path):
    body = "周柠把车票交给江岚。江岚转身离开。"
    edge = ("周柠", "GIVE", "江岚", 0, 10)
    store = Store(tmp_path, "v1-rules")
    with closing(store.db):
        key = store.add("station.txt", body.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(body), confirm=True))
        claimed = store.claim()
        assert claimed == (key, 1, 0, len(body))

    store = Store(tmp_path, "v1-rules", samples=True)
    with closing(store.db):
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert [book["id"] for book in store.books()] == [key]
        assert store.claim() == claimed
        store.finish(claimed, [edge])
        assert store.facts.lookup(store.visible(key, 1).scope, "周柠") == [edge]
        # The quote fits at 10, but the extracting job used later text too.
        store.progress(key, Change(revision=1, cursor=10, confirm=True))
        assert store.facts.lookup(store.visible(key, 2).scope, "周柠") == []
        store.progress(key, Change(revision=2, cursor=len(body), confirm=True))
        assert store.facts.lookup(store.visible(key, 3).scope, "周柠") == [edge]

    changed = Store(tmp_path, "other-pipeline")
    with closing(changed.db):
        assert changed.facts.lookup(changed.visible(key, 3).scope, "周柠") == []
        changed.delete(key)
        assert changed.db.execute("SELECT count(*) FROM facts").fetchone()[0] == 0
