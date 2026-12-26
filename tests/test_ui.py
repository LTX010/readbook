"""Exercise compiled React components against a temporary, local API."""

import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi import Response

from backend.external import ExternalModel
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


def run_reader(tmp_path, scenario, *, app=None):
    server = uvicorn.Server(
        uvicorn.Config(
            app or create_app(tmp_path, samples=True), log_level="error", access_log=False
        )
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
        "lateLookupAnswer",
        "previewDuringNavigation",
        "lateProgress",
        "staleErrors",
    ],
)
def test_assistant_delayed_responses(two_books, scenario):
    run_reader(two_books, scenario)


@pytest.mark.parametrize("scenario", ["recovery", "requeue"])
def test_assistant_degradation_and_recovery(tmp_path, scenario):
    class LocalStub:
        ready = None
        front = 0
        attempts = 0

        async def probe(self):
            pass

        async def plan(self, data):
            raise TimeoutError

        async def extract(self, text, a, b):
            self.attempts += 1
            if self.attempts <= 2:
                raise ValueError("invalid response")
            return []

        async def close(self):
            pass

    seed_story(tmp_path, read=True)
    model = LocalStub()
    app = create_app(tmp_path, model=model, samples=False)

    # The test drives the model from the browser without external services.
    @app.middleware("http")
    async def change_availability(request, call_next):
        if request.url.path == "/fixture/available":
            model.ready = (await request.json())["ready"]
            return Response(status_code=204)
        return await call_next(request)

    run_reader(tmp_path, scenario, app=app)
    assert model.attempts == 3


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


@pytest.mark.parametrize(
    "scenario",
    ["directQuestion", "questionsInLookup", "collapseAssistant", "characterFromUnreadPage"],
)
def test_assistant_interactions(tmp_path, scenario):
    seed_story(tmp_path, read=True)
    run_reader(tmp_path, scenario)


def test_contents_search_and_jump(tmp_path):
    seed_story(tmp_path)
    run_reader(tmp_path, "chapterDirectory")


def test_external_mode_in_all_question_fields(tmp_path):
    class ExternalStub(ExternalModel):
        def __init__(self):
            self.ready = True
            self.questions = []
            self.plans = []

        async def plan(self, data):
            self.plans.append(data["question"])
            assert data["anchor"] == "" and "山顶" not in str(data)
            if not data["observations"]:
                return {"tool": "search"}
            assert data["observations"][0]["ids"] == ["E1"]
            return {"tool": "finish"}

        async def choose(self, data):
            self.questions.append(data["question"])
            assert data["anchor"] == ""
            assert all("山顶" not in quote for quote in data["evidence"].values())
            return {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]}

        async def close(self):
            pass

    seed_story(tmp_path, read=True)
    model = ExternalStub()
    run_reader(tmp_path, "externalQuestions", app=create_app(tmp_path, model=model, samples=False))
    assert model.questions == ["谁捡起了伞？", "谁留下了信？", "谁捡起了伞？"]
    assert model.plans == [q for q in model.questions for _ in range(2)]


def test_character_card_and_late_portraits(tmp_path, monkeypatch):
    prompts = []

    class Pictures:
        mode = "external"

        async def generate(self, prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                raise TimeoutError
            return "data:image/png;base64,AA=="

    monkeypatch.setattr("backend.main.configured_service", Pictures)
    text = (
        "第一章 相逢\n医师林安左眉有一道浅疤，穿青色长衫。\n医师林安救下阿兰。\n"
        "木匠林安背着一把刨子。\n白露捡起伞。\n第二章 以后\n医师林安手持长剑。"
    )
    store = Store(tmp_path, "v1-rules")
    try:
        key = store.add("行旅.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, auto_chapter=1))
    finally:
        store.db.close()
    run_reader(tmp_path, "characterCard")
    assert len(prompts) == 3
    assert prompts[0] == prompts[1]
    assert "刨子" in prompts[2]


def test_character_model_opt_in_and_trace(tmp_path, monkeypatch):
    calls = []

    class TextService(ExternalModel):
        ready = True

        def __init__(self):
            pass

        async def choose(self, data):
            calls.append("review")
            assert data["task"] == "profile"
            return {
                "identity": data["eligible"]["identity"],
                "appearance": data["eligible"]["appearance"][:1],
                "highlights": data["eligible"]["highlights"],
            }

        async def close(self):
            pass

    class ImageService:
        mode = "local"

        async def generate(self, prompt):
            calls.append("image")
            assert "青色长衫" in prompt and "折扇" not in prompt
            return "data:image/png;base64,AA=="

    monkeypatch.setattr("backend.main.configured_service", ImageService)
    store = Store(tmp_path, "v1-rules")
    try:
        key = store.add("旧事.txt", "医师林安穿青色长衫。林安手持折扇。林安决定留下。".encode())[
            "id"
        ]
        store.progress(key, Change(revision=0, auto_chapter=1))
    finally:
        store.db.close()
    run_reader(
        tmp_path, "reviewProfile", app=create_app(tmp_path, model=TextService(), samples=False)
    )
    assert calls == ["review", "image"]
