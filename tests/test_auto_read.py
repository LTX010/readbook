"""Chapter thresholds and server-side bounds for automatic reading progress."""

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.text import TextIndex


@pytest.mark.parametrize(
    "length,seconds",
    [(1, 2), (500, 2), (501, 3), (1000, 3), (2000, 5), (3000, 7), (5000, 10), (10000, 10)],
)
def test_chapter_duration_in_code_points(length, seconds):
    text = "🌊" * length
    index = TextIndex(text, [0])
    for offset in (0, length - 1):
        page = index.page(offset, 3000, None)
        assert page["chapter_start"] == 0 and page["chapter_end"] == length
        assert page["read_seconds"] == seconds


def test_auto_progress_cannot_skip_or_rewind(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)
    text = (
        "第一章 开始\n夏岚在海边。🌊\n第二章 漫长\n"
        + "岸" * 4100
        + "。\n第三章 后来\n白桦捡到钥匙。"
    )
    with TestClient(create_app(tmp_path, samples=False)) as c:
        b = c.post("/api/books", files={"file": ("海边.txt", text.encode())}).json()
        path = "/api/books/" + b["id"]

        def update(**payload):
            return c.patch(path + "/progress", json=payload)

        first, second = text.index("第二章"), text.index("第三章")
        for chapter in (0, 2, 3, 4):
            assert update(revision=0, auto_chapter=chapter).status_code == 422
        assert update(revision=0, auto_chapter=1, cursor=len(text), confirm=True).status_code == 422
        assert update(revision=0, auto_chapter=1, confirm=True).status_code == 422
        assert update(revision=0, view_offset=second).json()["cursor"] == 0
        marked = update(revision=0, auto_chapter=1).json()
        assert (marked["cursor"], marked["view_offset"], marked["revision"]) == (first, second, 1)
        assert update(revision=0, auto_chapter=1).status_code == 409
        assert update(revision=1, auto_chapter=1).status_code == 422
        assert update(revision=1, auto_chapter=3).status_code == 422
        page = c.get(path + "/page?chapter=2").json()
        assert page["end"] < page["chapter_end"] == second
        assert page["unread_chapter"] == 2
        assert update(revision=1, auto_chapter=2).json()["cursor"] == second
        assert (
            c.post(path + "/find", json={"revision": 2, "term": "白桦"}).json()["selection"] is None
        )
        assert update(revision=2, auto_chapter=3).json()["cursor"] == len(text)
        assert update(revision=3, auto_chapter=3).status_code == 422
        assert update(revision=3, cursor=first + 2, confirm=True).status_code == 200
        assert update(revision=4, auto_chapter=2).json()["cursor"] == second


def test_large_chapter_windows_and_shelf_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)
    intro = "第一章 出航\n清晨。\n"
    chapter = "第二章 返航\n" + "船🌊" * 28000 + "\n"
    text = intro + chapter + "第三章 岸上\n钟声。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        book = c.post("/api/books", files={"file": ("海.txt", text.encode())}).json()
        path = "/api/books/" + book["id"]
        offset = len(intro) + 49321
        saved = c.patch(path + "/progress", json={"revision": 0, "view_offset": offset}).json()
        assert saved["cursor"] == 0
        assert c.get(path + "/page?limit=24001").status_code == 422
    with TestClient(create_app(tmp_path, samples=False)) as c:
        (saved,) = c.get("/api/books").json()
        assert (saved["view_chapter"], saved["view_offset"], saved["cursor"]) == (2, offset, 0)

        def window(pos):
            return c.get(path + "/page", params={"start": pos, "limit": 24000}).json()

        end = window(offset)
        middle = window(end["start"] - 1)
        start = window(middle["start"] - 1)
        assert start["text"] + middle["text"] + end["text"] == chapter
        assert end["end"] == end["chapter_end"] == len(intro + chapter)
        assert middle == window(start["end"])
        assert (
            c.patch(path + "/progress", json={"revision": 0, "auto_chapter": 2}).status_code == 422
        )
