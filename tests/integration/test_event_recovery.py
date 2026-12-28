"""Recovery against published #42 data, missing blocks and failed SQLite transactions."""

import asyncio
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from backend import jobs
from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.migrations import v1
from backend.migrations.events import COLUMNS, EVENT_VERSION
from backend.reading_agent.contracts import Span
from backend.reading_agent.memory.proof import resolve
from backend.storage import Store
from backend.text import chapters, chunks

FIRST = "周岚把银钥匙交给林越。"
LAST = "林越把银钥匙交给许芒。"
LONG = FIRST + "\n" + "风声很轻。\n" * 320 + LAST + "\n" + "雨声渐渐停了。\n" * 250
QUESTION = "银钥匙最近一次交给了谁？"
EDGE = ("周岚", "GIVE", "林越", 0, len(FIRST))

# Independent fixture from 599a6da:backend/storage.py, including the v2-only key.
EXPERIMENT = """
CREATE TABLE IF NOT EXISTS events(
 book_id TEXT NOT NULL, pipeline TEXT NOT NULL, block_start INTEGER NOT NULL,
 start INTEGER NOT NULL, end INTEGER NOT NULL, max_input_end INTEGER NOT NULL,
 subject TEXT NOT NULL, verb TEXT NOT NULL, object TEXT NOT NULL, item TEXT NOT NULL,
 CHECK(block_start <= start AND start < end AND end <= max_input_end),
 PRIMARY KEY(book_id,pipeline,start,end),
 FOREIGN KEY(book_id,block_start,max_input_end,pipeline)
   REFERENCES jobs(book_id,start,end,pipeline) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS event_block ON events(book_id,block_start,max_input_end,pipeline);
CREATE INDEX IF NOT EXISTS event_subject ON events(book_id,pipeline,subject);
CREATE INDEX IF NOT EXISTS event_object ON events(book_id,pipeline,object);
CREATE INDEX IF NOT EXISTS event_item ON events(book_id,pipeline,item);
ALTER TABLE jobs ADD COLUMN events_ready INTEGER NOT NULL DEFAULT 0;
CREATE INDEX pending_events ON jobs(pipeline,book_id,end) WHERE events_ready=0;
PRAGMA user_version=2;
"""


def seed_experiment(folder, schema):
    size = len(FIRST)
    with closing(sqlite3.connect(folder / "reader.sqlite")) as db, db:
        db.executescript(v1.DDL + schema)
        db.execute(
            "INSERT INTO books VALUES('k','sample.txt',?,?,0,1,?,2,1)",
            (size, json.dumps(chapters(FIRST)), size),
        )
        db.execute("INSERT INTO originals VALUES('k',?)", (FIRST,))
        db.execute("INSERT INTO jobs VALUES('k',0,?,'local','done',1,0,1)", (size,))
        db.execute("INSERT INTO facts VALUES('k',0,?,?,'local','周岚','GIVE','林越')", (size, size))
        db.execute(
            "INSERT INTO events VALUES('k','local',0,0,?,?,'旧数据','交给','林越','银钥匙')",
            (size, size),
        )


@pytest.mark.parametrize(
    "schema",
    [
        f"CREATE TABLE events({','.join(COLUMNS.split())});"
        + EXPERIMENT[EXPERIMENT.index("ALTER TABLE") :],
        EXPERIMENT.replace("subject TEXT NOT NULL", "subject BLOB NOT NULL"),
        EXPERIMENT.replace("item TEXT NOT NULL", "item TEXT"),
        EXPERIMENT.replace(
            "PRIMARY KEY(book_id,pipeline,start,end)", "PRIMARY KEY(book_id,start,end)"
        ),
        EXPERIMENT.replace(
            "CHECK(block_start <= start AND start < end AND end <= max_input_end)", "CHECK(1)"
        ),
        EXPERIMENT.replace("ON DELETE CASCADE", "ON DELETE RESTRICT"),
        EXPERIMENT.replace(
            "events_ready INTEGER NOT NULL DEFAULT 0", "events_ready INTEGER DEFAULT 0"
        ),
        EXPERIMENT.replace(
            "ON jobs(pipeline,book_id,end) WHERE events_ready=0", "ON books(filename)"
        ),
        EXPERIMENT + "CREATE TABLE extra(x REFERENCES events(book_id) ON DELETE CASCADE);",
    ],
)
def test_unknown_experiment_is_rejected_without_discarding_data(tmp_path, schema):
    seed_experiment(tmp_path, schema)
    path = tmp_path / "reader.sqlite"
    original = path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError):
        Store(tmp_path, "local")
    assert path.read_bytes() == original
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert db.execute("SELECT subject FROM events").fetchall() == [("旧数据",)]


@pytest.mark.parametrize("version", [1, 3])
def test_same_column_names_with_broken_base_constraint_are_rejected(tmp_path, version):
    path = tmp_path / "reader.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(v1.DDL.replace("body TEXT NOT NULL", "body TEXT"))
        if version == 3:
            from backend.migrations.events import migrate

            migrate(db, 1)
        else:
            v1.initialize(db, None)
    before = path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError, match="originals"):
        Store(tmp_path, "local")
    assert path.read_bytes() == before


def test_known_v2_preserves_done_relations_and_rebuilds_events_once(tmp_path):
    seed_experiment(tmp_path, EXPERIMENT)
    with closing(sqlite3.connect(tmp_path / "reader.sqlite")) as old:
        old.execute("ANALYZE")
    for first_open in (True, False):
        store = Store(tmp_path, "local")
        with closing(store.db) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 3
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert store.meta("k", 1)["view_offset"] == 2
            prefix = store.visible("k", 1)
            assert store.claim() is None
            assert store.facts.lookup_scoped(prefix.scope, "周岚") == [(*EDGE, len(FIRST))]
            if first_open:
                assert not store.events_ready(prefix.scope)
                assert not db.execute("SELECT 1 FROM events").fetchone()
                assert store.backfill_events()
            assert not store.backfill_events()
            assert store.events_ready(prefix.scope)
            assert [e.subject for e in store.events(prefix, "银钥匙")] == ["周岚"]
            assert tuple(db.execute("SELECT state,attempts FROM jobs").fetchone()) == ("done", 1)


def populate(store, text=FIRST):
    key = store.add("sample.txt", text.encode())["id"]
    result = store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    return store.visible(key, result["revision"]).scope


def complete(store):
    while job := store.claim():
        store.finish(job, [])


@pytest.mark.parametrize("restart", [False, True])
def test_missing_middle_never_authorizes_old_last_transfer(tmp_path, monkeypatch, restart):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")
    store = Store(tmp_path, "local")
    with closing(store.db) as db:
        scope = populate(store, LONG)
        complete(store)
        assert store.events_ready(scope)
        _, missing, _ = chunks(LONG, scope.cursor)
        with db:
            db.execute("DELETE FROM jobs WHERE start=? AND end=?", missing)
        agent = ReadingAgent(store)
        tools = agent.tools(scope.book_id, scope.revision, Span(3, 6))
        before = db.total_changes
        assert not store.events_ready(scope)
        assert resolve(tools, QUESTION, indexed=True).outcome == "not_ready"
        early = asyncio.run(agent.run(scope.book_id, scope.revision, None, QUESTION))
        assert FIRST not in [q["text"] for q in early["items"]]
        assert db.total_changes == before
        if not restart:
            assert store.backfill_events()
            assert store.events_ready(scope)
    store = Store(tmp_path, "local")
    with closing(store.db):
        job = store.claim()
        assert job[2:4] == missing and store.claim() is None
        store.finish(job, [])
        assert store.events_ready(scope)
        assert not store.backfill_events()
        result = asyncio.run(ReadingAgent(store).run(scope.book_id, scope.revision, None, QUESTION))
        assert [q["text"] for q in result["items"]] == [LAST]
        assert not store.db.execute("PRAGMA foreign_key_check").fetchall()


def test_external_gap_is_repaired_without_stealing_a_live_claim(tmp_path):
    store = Store(tmp_path, "local")
    with closing(store.db) as db:
        scope = populate(store, LONG)
        active = store.claim()
        complete(store)
        assert store.backfill_events() and not store.backfill_events()
        with closing(sqlite3.connect(tmp_path / "reader.sqlite")) as external, external:
            external.execute("PRAGMA foreign_keys=ON")
            external.execute("DELETE FROM jobs WHERE start=0")
        assert not store.events_ready(scope)
        assert store.backfill_events()
        assert store.events_ready(scope)
        assert (
            db.execute("SELECT claim_id FROM jobs WHERE state='running'").fetchone()[0]
            == active.token
        )
        store.finish(active, [])
        assert store.claim().start == 0
        assert store.claim() is None


def test_overlap_is_not_contiguous_coverage(tmp_path):
    store = Store(tmp_path, "local")
    with closing(store.db) as db:
        scope = populate(store)
        complete(store)
        with db:
            db.execute(
                """INSERT INTO jobs(book_id,start,end,pipeline,state,event_version)
                          VALUES(?,1,?,'local','done',?)""",
                (scope.book_id, scope.cursor, EVENT_VERSION),
            )
        assert not store.events_ready(scope)
        assert not store.backfill_events()
        assert store.events_ready(scope)
        assert store.claim() is None


FAIL_INSERT = """CREATE TEMP TRIGGER reject_event BEFORE INSERT ON events
                 BEGIN SELECT RAISE(ABORT,'injected'); END"""


def test_write_rollback_releases_only_its_claim_and_limits_retries(tmp_path):
    store = Store(tmp_path, "local")
    with closing(store.db) as db:
        scope = populate(store)
        db.execute(FAIL_INSERT)
        first = store.claim()
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            store.finish(first, [EDGE])
        assert not db.execute("SELECT 1 FROM facts").fetchone()
        assert not store.events_ready(scope)
        second = store.claim()
        assert first[:4] == second[:4] and first.token != second.token
        store.release(first)
        assert db.execute("SELECT claim_id FROM jobs").fetchone()[0] == second.token
        with pytest.raises(sqlite3.IntegrityError, match="injected"):
            store.finish(second, [EDGE])
        assert (
            store.claim() is None and store.analysis(scope.book_id, scope.revision)["failed"] == 1
        )
        db.execute("DROP TRIGGER reject_event")
        store.retry(scope.book_id, scope.revision)
        current = store.claim()
        store.release(second)
        store.finish(current, [EDGE])
        store.release(current)
        assert store.claim() is None and store.events_ready(scope)
        assert store.analysis(scope.book_id, scope.revision)["done"] == 1
        assert store.facts.lookup_scoped(scope, "周岚") == [(*EDGE, len(FIRST))]


@pytest.mark.parametrize("fault", ["claim", "finish", "cleanup", "backfill"])
def test_worker_waits_after_storage_fault_then_resumes(tmp_path, monkeypatch, fault):
    store = Store(tmp_path, "local")
    with closing(store.db) as db:
        scope = populate(store)
        if fault == "backfill":
            with db:
                db.execute("UPDATE jobs SET state='done'")
        if fault == "claim":
            db.execute("""CREATE TEMP TRIGGER reject_claim BEFORE UPDATE OF state ON jobs
                          WHEN NEW.state='running' BEGIN SELECT RAISE(ABORT,'claim'); END""")
        else:
            db.execute(FAIL_INSERT)
        if fault == "cleanup":
            db.execute("""CREATE TEMP TRIGGER reject_release BEFORE UPDATE OF state ON jobs
                          WHEN OLD.state='running' AND NEW.state='queued'
                          BEGIN SELECT RAISE(ABORT,'release'); END""")
        waits = []

        async def recover(delay):
            waits.append(delay)
            if len(waits) == 1:
                assert delay >= 0.5
                assert not store.events_ready(scope)
                for trigger in ("reject_event", "reject_release", "reject_claim"):
                    db.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            else:
                assert store.events_ready(scope)
                assert store.analysis(scope.book_id, scope.revision)["done"] == 1
                raise asyncio.CancelledError

        monkeypatch.setattr(jobs, "asyncio", SimpleNamespace(sleep=recover))
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(jobs.worker(store))
        assert len(waits) == 2
        assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
