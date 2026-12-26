from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from backend import storage
from backend.main import Change, create_app
from backend.storage import Store

GUIDE = "斗破苍穹（剧情导读）.txt"
FULL = "斗破苍穹.txt"
LOCAL_TEXT = "第1章 本机副本\n测试用段落。\n第2章 第二节\n另一段。".encode()


def local_copy(directory, data=LOCAL_TEXT):
    path = directory / "imports" / FULL
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)


def open_reader(directory):
    return TestClient(create_app(directory, samples=True))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)


@pytest.mark.parametrize("broken", [False, True])
def test_bundled_guide_and_first_question(tmp_path, broken):
    if broken:
        local_copy(tmp_path, b"\xff")
    with open_reader(tmp_path) as c:
        (book,) = c.get("/api/books").json()
        assert (book["filename"], book["chapter_count"], book["cursor"]) == (GUIDE, 18, 0)
        path = "/api/books/" + book["id"]
        c.patch(path + "/progress", json={"revision": 0, "auto_chapter": 1}).raise_for_status()
        answer = c.post(
            path + "/ask", json={"revision": 1, "question": "萧炎的测验结果是什么？"}
        ).json()
        assert "三段斗之气" in answer["items"][0]["text"]


def test_local_copy_wins_and_respects_deletion(tmp_path):
    local_copy(tmp_path)
    with open_reader(tmp_path) as c:
        (book,) = c.get("/api/books").json()
        assert (book["filename"], book["chapter_count"]) == (FULL, 2)
        assert c.delete("/api/books/" + book["id"]).is_success
    with open_reader(tmp_path) as c:
        assert c.get("/api/books").json() == []


def test_local_copy_after_reading_guide_preserves_both_progress_and_deletion(tmp_path):
    with open_reader(tmp_path) as c:
        (guide,) = c.get("/api/books").json()
        c.patch(
            "/api/books/" + guide["id"] + "/progress", json={"revision": 0, "auto_chapter": 1}
        ).raise_for_status()
    local_copy(tmp_path)
    with open_reader(tmp_path) as c:
        full, old = c.get("/api/books").json()
        assert full["filename"] == FULL and full["cursor"] == 0
        assert old["id"] == guide["id"] and old["cursor"] > 0
        assert c.delete("/api/books/" + full["id"]).is_success
    with open_reader(tmp_path) as c:
        assert c.get("/api/books").json() == [old]


@pytest.mark.parametrize("read,original", [(False, True), (True, True), (False, False)])
def test_legacy_upgrade_only_replaces_unread_bundled_sample(tmp_path, monkeypatch, read, original):
    text = "旧" * 821
    if original:
        monkeypatch.setattr(storage, "LEGACY_DIGEST", sha256(text.encode()).hexdigest())
    store = Store(tmp_path, "v1-rules")
    try:
        with store.db:
            old = store._add("雾港来信.txt", text, 0, 0)
            store.db.execute("PRAGMA user_version = 1")
        if read:
            old = store.progress(old["id"], Change(revision=0, auto_chapter=1))
    finally:
        store.db.close()

    with open_reader(tmp_path) as c:
        books = c.get("/api/books").json()
        if not original:
            assert books == [old]
        else:
            assert books[0]["filename"] == GUIDE
            assert books[1:] == ([old] if read else [])


def test_seeding_disabled(tmp_path, monkeypatch):
    local_copy(tmp_path)
    monkeypatch.setenv("SEED_SAMPLES", "0")
    with TestClient(create_app(tmp_path)) as c:
        assert c.get("/api/books").json() == []


def test_manual_full_import_is_not_duplicated_or_restored(tmp_path):
    with open_reader(tmp_path) as c:
        (guide,) = c.get("/api/books").json()
        full = c.post("/api/books", files={"file": (FULL, LOCAL_TEXT)}).json()
    local_copy(tmp_path)
    with open_reader(tmp_path) as c:
        assert c.get("/api/books").json() == [full, guide]
        assert c.delete("/api/books/" + full["id"]).is_success
    with open_reader(tmp_path) as c:
        assert c.get("/api/books").json() == [guide]
