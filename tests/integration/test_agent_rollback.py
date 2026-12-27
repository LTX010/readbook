"""Exercise both rollback paths on disposable SQLite copies, including committed WAL data."""

import json
import sqlite3
from contextlib import closing, contextmanager

import pytest
from fastapi.testclient import TestClient

from backend import storage
from backend.main import create_app
from backend.migrations import v1
from backend.text import chapters

TITLE = "同名.txt"
FIRST = "许安把笔借给江兰。"
SECOND = "江兰把笔交给林越。"
BODY = FIRST + "\n🌙𠮷\n" + SECOND + "\n尚未读到这里。"
CURSOR = BODY.index(SECOND) + len(SECOND)
PIPELINE = "v1-rules"
# Only the old reader's columns may cross the downgrade boundary.
V1_FIELDS = {
    "books": "id,filename,n_chars,starts,cover,touched,cursor,view_offset,revision",
    "originals": "book_id,body",
    "jobs": "book_id,start,end,pipeline,state,attempts,priority",
    "facts": "book_id,start,end,max_input_end,pipeline,subject,predicate,object",
}


def connect(folder, *, readonly=False):
    file = folder / "reader.sqlite"
    if readonly:
        return sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)
    folder.mkdir()
    return sqlite3.connect(file)


def reader_rows(db):
    return {
        table: db.execute(f"SELECT {columns} FROM {table} ORDER BY {columns}").fetchall()
        for table, columns in V1_FIELDS.items()
    }


def inventory(db):
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    data = reader_rows(db)
    texts = dict(data["originals"])
    assert set(texts) == {book[0] for book in data["books"]}
    for key, _, size, _, _, _, cursor, view, _ in data["books"]:
        assert size == len(texts[key]) and 0 <= cursor <= size and 0 <= view <= size, (
            "invalid reader position"
        )
    version = db.execute("PRAGMA user_version").fetchone()[0]
    return {
        "version": version,
        "schema": db.execute("SELECT name,sql FROM sqlite_master ORDER BY name").fetchall(),
        "reader": data,
        "coverage": db.execute("SELECT * FROM jobs ORDER BY book_id,start").fetchall(),
        "events": db.execute("SELECT * FROM events ORDER BY book_id,start").fetchall()
        if version == 3
        else [],
    }


def backup(source, destination):
    expected = inventory(source)
    with closing(connect(destination)) as target:
        source.backup(target)
        assert inventory(target) == expected
    return expected


@pytest.fixture
def baseline(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    monkeypatch.setenv("ENABLE_PROFILE", "0")
    monkeypatch.setenv("PIPELINE_VERSION", "v1")
    folder = tmp_path / "before"
    # Use the original DDL, without opening the new Store on the backup.
    with closing(connect(tmp_path / "old-reader")) as old:
        old.executescript(v1.DDL)
        old.execute("PRAGMA wal_autocheckpoint=0")
        old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with old:
            v1.initialize(old, None)
            for key in ("active", "removed"):
                old.execute(
                    "INSERT INTO books VALUES(?,?,?,?,?,?,?,?,?)",
                    (key, TITLE, len(BODY), json.dumps(chapters(BODY)), 0, 1, len(FIRST), 3, 1),
                )
                old.execute("INSERT INTO originals VALUES(?,?)", (key, BODY))
                old.execute(
                    "INSERT INTO jobs VALUES(?,?,?,?,?,?,?)",
                    (key, 0, len(FIRST), PIPELINE, "done", 1, 0),
                )
                old.execute(
                    "INSERT INTO facts VALUES(?,?,?,?,?,?,?,?)",
                    (key, 0, len(FIRST), len(FIRST), PIPELINE, "许安", "GIVE", "江兰"),
                )
        assert (tmp_path / "old-reader/reader.sqlite-wal").stat().st_size > 0
        snapshot = backup(old, folder)
    assert snapshot["version"] == 1 and len(snapshot["reader"]["facts"]) == 2
    return folder, snapshot


@contextmanager
def running(folder, version, monkeypatch):
    monkeypatch.setenv("AGENT_VERSION", version)
    with TestClient(create_app(folder, samples=False)) as client:
        health = client.get("/api/health").json()
        assert health["agent_version"] == version and health["database"] and health["app"]
        yield client


def progress(client, key, revision, cursor, view):
    response = client.patch(
        f"/api/books/{key}/progress",
        json={"revision": revision, "cursor": cursor, "view_offset": view, "confirm": True},
    )
    assert response.status_code == 200
    book = response.json()
    assert book["revision"] == revision + 1
    return book


def check_read(client, book):
    path = "/api/books/" + book["id"]
    page = client.get(path + "/page").json()["book"]
    for field in ("id", "cursor", "view_offset", "revision"):
        assert page[field] == book[field]
    result = client.post(
        path + "/ask", json={"revision": book["revision"], "question": "江兰把笔交给谁？"}
    ).json()
    assert result["book_id"] == book["id"] and result["status"] == "RAW_ONLY"
    assert [item["text"] for item in result["items"]] == [SECOND]
    source = client.get(
        path + "/source",
        params={"start": BODY.index(SECOND), "end": CURSOR, "revision": book["revision"]},
    ).json()
    assert source["text"] == SECOND and source["line"] == 3
    assert "尚未读到" not in str(source)
    assert client.get(path + "/page").json()["book"] == page


def switch_and_save(tmp_path, baseline, monkeypatch):
    before, original = baseline
    live = tmp_path / "live"
    with closing(connect(before, readonly=True)) as src:
        backup(src, live)
    with running(live, "v2", monkeypatch) as client:
        assert len(client.get("/api/books").json()) == 2
        kept = progress(client, "active", 1, CURSOR, 12)
        assert client.delete("/api/books/removed").status_code == 204
        new = client.post("/api/books", files={"file": (TITLE, BODY.encode())}).json()
        assert new["id"] not in {"active", "removed"}
        added = progress(client, new["id"], 0, CURSOR, 9)
        check_read(client, kept)
    with running(live, "legacy", monkeypatch) as client:
        assert {b["id"] for b in client.get("/api/books").json()} == {"active", new["id"]}
        assert client.get("/api/books/removed/page").status_code == 404
        assert (
            client.post(
                "/api/books/active/ask", json={"revision": 1, "question": "谁？"}
            ).status_code
            == 409
        )
        check_read(client, kept)
        check_read(client, added)
        # A reader may also make progress after reverting the execution path.
        latest = progress(client, added["id"], 1, len(BODY), 15)
    with running(live, "v2", monkeypatch) as client:
        check_read(client, kept)
        page = client.get("/api/books/" + latest["id"] + "/page").json()["book"]
        assert page["cursor"] == len(BODY) and page["revision"] == 2 and page["view_offset"] == 15
    after = tmp_path / "after"
    with closing(connect(live, readonly=True)) as src:
        saved = backup(src, after)
    assert saved["version"] == 3
    with closing(connect(before, readonly=True)) as src:
        assert inventory(src) == original
    return after, saved


def restore_for_v1(before, after, staging):
    """Test-only reconciliation, always to a fresh copy. Both backup files remain read-only."""
    with closing(connect(before, readonly=True)) as previous:
        backup(previous, staging)
    with (
        closing(connect(after, readonly=True)) as current,
        closing(sqlite3.connect(staging / "reader.sqlite")) as target,
    ):
        updated = inventory(current)
        assert updated["version"] == 3 and inventory(target)["version"] == 1
        target.execute("PRAGMA foreign_keys=ON")
        with target:
            # Replace only the staging copy. Preserve IDs, including delete/re-import by filename.
            target.execute("DELETE FROM books")
            for table, fields in V1_FIELDS.items():
                args = ",".join("?" for _ in fields.split(","))
                target.executemany(
                    f"INSERT INTO {table}({fields}) VALUES({args})", updated["reader"][table]
                )
            assert inventory(target)["reader"] == updated["reader"]


def test_switch_execution_then_restore_old_schema_with_new_data(tmp_path, baseline, monkeypatch):
    after, saved = switch_and_save(tmp_path, baseline, monkeypatch)
    before, old = baseline
    staging = tmp_path / "restored"
    restore_for_v1(before, after, staging)
    with closing(connect(staging, readonly=True)) as restored:
        check = inventory(restored)
        assert check["version"] == 1 and check["schema"] == old["schema"]
        assert check["reader"] == saved["reader"]
        assert {b[6] for b in check["reader"]["books"]} == {CURSOR, len(BODY)}
    # Open a separate copy with the current reader to test the restored backup and new queue.
    reopened = tmp_path / "reopen"
    with closing(connect(staging, readonly=True)) as src:
        backup(src, reopened)
    with running(reopened, "legacy", monkeypatch) as client:
        active = next(b for b in client.get("/api/books").json() if b["id"] == "active")
        assert active["revision"] == 2 and active["view_offset"] == 12
        check_read(client, active)
    with closing(connect(after, readonly=True)) as src:
        assert inventory(src) == saved


def test_migration_interruption_preserves_old_store_and_can_retry(tmp_path, baseline, monkeypatch):
    before, old = baseline
    copy = tmp_path / "interrupted"
    with closing(connect(before, readonly=True)) as src:
        backup(src, copy)
    migrate = storage.migrate

    def interrupted(db, version):
        migrate(db, version)
        raise sqlite3.OperationalError("injected interruption before commit")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "migrate", interrupted)
        with pytest.raises(sqlite3.OperationalError, match="injected"), running(copy, "v2", patch):
            pytest.fail("startup continued after failed migration")
    with closing(connect(copy, readonly=True)) as src:
        assert inventory(src) == old
    with running(copy, "legacy", monkeypatch) as client:
        assert {b["id"] for b in client.get("/api/books").json()} == {"active", "removed"}
    with closing(connect(copy, readonly=True)) as src:
        assert inventory(src)["reader"] == old["reader"]


def test_read_only_copy_fails_before_serving_and_preserves_progress(
    tmp_path, baseline, monkeypatch
):
    from types import SimpleNamespace

    original, old = baseline
    copy = tmp_path / "readonly"
    with closing(connect(original, readonly=True)) as src:
        backup(src, copy)

    # A read-only SQLite connection is deterministic even for a privileged test user.
    def readonly(path):
        assert path == copy / "reader.sqlite"
        return connect(copy, readonly=True)

    monkeypatch.setattr(storage, "sqlite3", SimpleNamespace(connect=readonly, Row=sqlite3.Row))
    with (
        pytest.raises(sqlite3.OperationalError, match="readonly"),
        running(copy, "v2", monkeypatch),
    ):
        pytest.fail("a non-writable reader must not report a successful startup")
    with closing(connect(copy, readonly=True)) as src:
        assert inventory(src) == old


def test_invalid_new_progress_stops_reconciliation_without_overwriting_backups(
    tmp_path, baseline, monkeypatch
):
    before, old = baseline
    after, saved = switch_and_save(tmp_path, baseline, monkeypatch)
    broken = tmp_path / "broken"
    with closing(connect(after, readonly=True)) as src:
        backup(src, broken)
    with closing(sqlite3.connect(broken / "reader.sqlite")) as db, db:
        db.execute("UPDATE books SET cursor=n_chars+1 WHERE id='active'")
    staging = tmp_path / "staging"
    with pytest.raises(AssertionError, match="invalid reader position"):
        restore_for_v1(before, broken, staging)
    for folder, expected in ((before, old), (after, saved), (staging, old)):
        with closing(connect(folder, readonly=True)) as src:
            assert inventory(src) == expected
