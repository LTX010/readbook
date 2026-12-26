"""Exercise compiled React components against a temporary, local API."""

import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from backend.main import Change, create_app
from backend.storage import Store

FRONTEND = Path(__file__).parents[1] / "frontend"
STORY = (
    "第一章 归途\n林安是医生。\n医生留下信。\n另一个林安是木匠。\n"
    "木匠林安打开门。屋里很暗。\n白露捡起伞。\n第二章 晴天\n林安去了山顶。"
)

pytestmark = pytest.mark.skipif(
    not (FRONTEND / "dist" / "index.html").exists()
    or not (FRONTEND / "node_modules" / "jsdom").exists()
    or not shutil.which("node"),
    reason="Build frontend and install jsdom first",
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)


def run_reader(tmp_path, scenario):
    server = uvicorn.Server(
        uvicorn.Config(create_app(tmp_path, samples=True), log_level="error", access_log=False)
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            subprocess.run(
                ["node", "tests/run.mjs", origin, scenario], cwd=FRONTEND, check=True, timeout=25
            )
        finally:
            server.should_exit = True
            thread.join(timeout=4)


def seed_story(tmp_path, *, read=False):
    store = Store(tmp_path, "v1-rules")
    try:
        key = store.add("归途.txt", STORY.encode())["id"]
        if read:
            store.progress(key, Change(revision=0, cursor=STORY.index("第二章"), confirm=True))
    finally:
        store.db.close()


def test_reader_agent_flow(tmp_path):
    run_reader(tmp_path, "agent")


def test_resume_after_auto_read_and_jump(tmp_path):
    seed_story(tmp_path)
    # Each run reopens the same database in a fresh app and browser context.
    run_reader(tmp_path, "autoRead")
    run_reader(tmp_path, "resume")
    run_reader(tmp_path, "reopen")


def test_flush_pending_scroll_on_exit(tmp_path):
    seed_story(tmp_path)
    run_reader(tmp_path, "exit")


def test_rollback_then_jump_within_same_book(tmp_path):
    seed_story(tmp_path, read=True)
    run_reader(tmp_path, "rollbackThenJump")


def test_mentions_card(tmp_path):
    seed_story(tmp_path, read=True)
    run_reader(tmp_path, "mentions")


@pytest.fixture
def two_books(tmp_path):
    store = Store(tmp_path, "v1-rules")
    try:
        for name, read, unread in [
            ("山路", "第一章 山路\n林安在山顶修路。\n林安把石锤交给程青。", ""),
            (
                "纸舟",
                "第一章 纸舟\n林安在河滩捡到纸舟。\n苏禾在桥边等船。\n林安把纸舟交给苏禾。\n林安沿河回家。",
                "屋内藏有地图。",
            ),
        ]:
            key = store.add(name + ".txt", (read + unread).encode())["id"]
            store.progress(key, Change(revision=0, cursor=len(read), confirm=True))
    finally:
        store.db.close()
    return tmp_path


def test_card_answer_and_relation_sources(two_books):
    run_reader(two_books, "sources")


@pytest.mark.parametrize(
    "scenario",
    [
        "rollback",
        "rollbackThenSwitch",
        "switchBooks",
        "switchPeople",
        "cachedResults",
        "latePreview",
        "previewDuringNavigation",
        "lateProgress",
        "staleErrors",
    ],
)
def test_assistant_delayed_responses(two_books, scenario):
    run_reader(two_books, scenario)


@pytest.mark.parametrize("scenario", ["activeTime", "skipAhead", "longChapter"])
def test_automatic_chapter_progress(tmp_path, scenario):
    if scenario == "longChapter":
        store = Store(tmp_path, "v1-rules")
        try:
            text = "第一章 长路\n".ljust(4997, "海") + "终点\n第二章 到达\n归家。"
            store.add("长路.txt", text.encode())
        finally:
            store.db.close()
    else:
        seed_story(tmp_path)
    run_reader(tmp_path, scenario)


@pytest.mark.parametrize("scenario", ["immersive", "typography", "interruptedChapter"])
def test_reading_controls(tmp_path, scenario):
    seed_story(tmp_path)
    run_reader(tmp_path, scenario)


@pytest.mark.parametrize("scenario", ["immersiveAssistant", "immersiveMobile"])
def test_immersive_assistant(tmp_path, scenario):
    seed_story(tmp_path, read=True)
    run_reader(tmp_path, scenario)


def test_partial_progress_and_large_chapter(tmp_path):
    store = Store(tmp_path, "v1-rules")
    try:
        first = "第一章 岸边\n".ljust(29, "海") + "\n"
        text = first + "第二章 远航\n" + "🌊" * 55000 + "终点"
        key = store.add("海路.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, auto_chapter=1, view_offset=len(first) + 3010))
    finally:
        store.db.close()
    run_reader(tmp_path, "partialProgress")
