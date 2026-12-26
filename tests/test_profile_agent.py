"""Agent paths for profile retrieval, optional model decisions and image handoff."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.bm25 import BM25Index
from backend.inference import Model
from backend.main import create_app
from backend.planning import MAX_CHARS, MAX_QUOTES, MAX_STEPS
from backend.profile import ProfileTask

READ = "医师林安穿青色长衫。\n林安的别名是阿宁。\n阿宁手持折扇。\n阿宁决定留下。\n林安救下阿兰。\n"
HIDDEN = "第二章 未读\n阿宁手持匕首。"
EMPTY = {"identity": [], "appearance": [], "highlights": []}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for key in ("ENABLE_INFERENCE", "PORTRAIT_BASE_URL", "PORTRAIT_MODEL", "PORTRAIT_API_KEY"):
        monkeypatch.delenv(key, raising=False)


def seed(c, text=READ):
    book = c.post("/api/books", files={"file": ("私密书名.txt", (text + HIDDEN).encode())}).json()
    path = "/api/books/" + book["id"]
    c.patch(
        path + "/progress", json={"revision": 0, "cursor": len(text), "confirm": True}
    ).raise_for_status()
    start = text.index("林安")
    return path, {"revision": 1, "selection": {"start": start, "end": start + 2}}


def reply(data):
    return httpx.Response(
        200, json={"choices": [{"message": {"content": json.dumps(data, ensure_ascii=False)}}]}
    )


def test_profile_runs_through_agent_and_retrieves_by_facet(tmp_path, monkeypatch):
    tasks, queries = [], []
    run, rank = ReadingAgent.run, BM25Index.rank

    async def capture(self, *args):
        tasks.append(args[-1])
        return await run(self, *args)

    def record(self, text, term, question, *args):
        assert "匕首" not in text
        queries.append((term, question))
        return rank(self, text, term, question, *args)

    monkeypatch.setattr(ReadingAgent, "run", capture)
    monkeypatch.setattr(BM25Index, "rank", record)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, body = seed(c)
        card = c.post(path + "/profile", json=body).json()
        assert isinstance(tasks[0], ProfileTask)
        assert card["intent"] == "profile" and card["engine"] == "rules"
        assert card["tools"][0] == "check_scope" and card["tools"][-1] == "verify"
        assert [q[0] for q in queries] == ["林安", "林安", "林安", "阿宁"]
        assert [s["facet"] for s in card["steps"]] == [
            "identity",
            "appearance",
            "highlights",
            "alias",
        ]
        assert card["steps"][-1]["source"] in card["steps"][0]["ids"]
        assert [i["value"] for i in card["appearance"]] == ["穿青色长衫", "手持折扇"]
        assert "匕首" not in str(card)


def test_external_profile_requires_a_click_and_portrait_uses_reviewed_sources(
    tmp_path, monkeypatch
):
    for name, value in {
        "ENABLE_INFERENCE": "external",
        "LLM_BASE_URL": "https://model.example.test/v1",
        "LLM_MODEL": "text",
        "LLM_API_KEY": "secret",
    }.items():
        monkeypatch.setenv(name, value)
    requests = []

    class Pictures:
        mode = "local"

        async def generate(self, prompt):
            assert (
                "手持折扇" in prompt
                and "长衫" not in prompt
                and "林安" not in prompt
                and "阿宁" not in prompt
            )
            return "data:image/png;base64,AA=="

    monkeypatch.setattr("backend.main.configured_service", Pictures)

    async def handle(self, request):
        messages = json.loads(request.content)["messages"]
        payload = json.loads(messages[1]["content"])
        requests.append(payload)
        assert payload["task"] == "profile"
        assert not any(k in str(payload) for k in ("私密书名", "匕首", "未读", "secret"))
        assert len(payload["observations"]) <= MAX_STEPS
        assert len(payload["evidence"]) <= MAX_QUOTES
        assert sum(map(len, payload["evidence"].values())) <= MAX_CHARS
        if len(requests) == 1:
            return reply({"tool": "search", **payload["aliases"][0]})
        assert payload["observations"][-1]["term"] == "阿宁"
        by_text = {v: k for k, v in payload["evidence"].items()}
        return reply(
            {
                "identity": [payload["aliases"][0]["source"]],
                "appearance": [by_text["阿宁手持折扇。"]],
                "highlights": [by_text["阿宁决定留下。"]],
            }
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, body = seed(c)
        default = c.post(path + "/profile", json=body).json()
        assert default["engine"] == "rules" and default["external"] and not requests
        card = c.post(path + "/profile", json={**body, "use_external": True}).json()
        assert card["engine"] == "model" and not card["fallback"]
        assert "plan" in card["tools"] and "select" in card["tools"]
        assert [a["value"] for a in card["appearance"]] == ["手持折扇"]
        assert [a["source"]["text"] for a in card["highlights"]] == ["阿宁决定留下。"]
        image = {**body, "service": "local", "profile_ref": card["profile_ref"]}
        assert c.post(path + "/profile/portrait", json={**image, "candidate": 1}).status_code == 422
        assert c.post(path + "/profile/portrait", json=image).json()["image"]
        assert len(requests) == 2
        c.patch(
            path + "/progress", json={"revision": 1, "cursor": 0, "confirm": True}
        ).raise_for_status()
        assert c.post(path + "/profile/portrait", json=image).status_code == 409
        assert not c.app.state.portraits.cards


class Local:
    ready = True
    front = 0

    async def probe(self):
        pass

    async def close(self):
        pass

    async def extract(self, *args):
        return []


@pytest.mark.parametrize(
    "failure,reason",
    [
        ("action", "invalid_action"),
        ("forged", "invalid_selection"),
        ("field", "invalid_selection"),
        ("orphan", "invalid_selection"),
        ("free_text", "invalid_response"),
        ("timeout", "timeout"),
        ("unavailable", "unavailable"),
    ],
)
def test_bad_profile_model_is_isolated_from_rule_selection(tmp_path, failure, reason):
    class Stub(Local):
        async def plan(self, payload):
            if failure == "action":
                return {"tool": "search", "term": "阿兰", "source": "E1"}
            return {"tool": "search", **payload["aliases"][0]}

        async def choose(self, payload):
            if failure == "timeout":
                raise TimeoutError
            if failure == "unavailable":
                raise httpx.ReadError("provider error")
            if failure == "free_text":
                return {**EMPTY, "invented": "无依据的人物信息"}
            if failure == "field":
                return {**EMPTY, "appearance": [payload["eligible"]["highlights"][0]]}
            if failure == "orphan":
                return {**EMPTY, "appearance": [payload["eligible"]["appearance"][-1]]}
            return {**EMPTY, "highlights": ["E99"]}

    model = Stub()
    with TestClient(create_app(tmp_path, model=model, samples=False)) as c:
        path, body = seed(c)
        card = c.post(path + "/profile", json=body).json()
        assert card["fallback"] == reason and card["engine"] == "rules"
        assert "fallback" in card["tools"]
        model.ready = False
        rules = c.post(path + "/profile", json=body).json()
        for field in ("identity", "appearance", "highlights", "steps"):
            assert card[field] == rules[field]


def test_local_model_structured_selection_can_abstain(tmp_path, monkeypatch):
    class OnDevice(Model):
        async def probe(self):
            pass

        async def extract(self, *args):
            return []

    model = OnDevice()
    model.ready = True
    calls = []

    async def handle(self, request):
        body = json.loads(request.content)
        calls.append(body["response_format"]["json_schema"]["name"])
        return reply(EMPTY)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, model=model, samples=False)) as c:
        path, body = seed(c, "林安决定留下。林安穿青色长衫。")
        card = c.post(path + "/profile", json=body).json()
        assert calls == ["ProfileSelection"] and card["engine"] == "model"
        assert not card["appearance"] and not card["highlights"] and len(card["identity"]) == 1


def test_progress_changes_during_planning_stop_before_selection(tmp_path):
    began, release = threading.Event(), threading.Event()

    class Slow(Local):
        async def plan(self, payload):
            began.set()
            await asyncio.to_thread(release.wait, 4)
            return {"tool": "search", **payload["aliases"][0]}

        async def choose(self, payload):
            pytest.fail("Expired scope must not reach selection")

    with (
        TestClient(create_app(tmp_path, model=Slow(), samples=False)) as c,
        ThreadPoolExecutor(1) as pool,
    ):
        path, body = seed(c)
        pending = pool.submit(c.post, path + "/profile", json=body)
        try:
            assert began.wait(3)
            c.patch(
                path + "/progress", json={"revision": 1, "cursor": 0, "confirm": True}
            ).raise_for_status()
        finally:
            release.set()
        assert pending.result().status_code == 409


def test_model_can_promote_a_cross_chapter_action_beyond_local_templates(tmp_path):
    class Reviewer(Local):
        async def choose(self, data):
            assert data["anchor"] == "林安"
            assert data["task"] == "profile"
            ids = data["eligible"]["highlights"]
            pick = next(eid for eid in ids if "干粮" in data["evidence"][eid])
            return {**EMPTY, "highlights": [pick]}

    model = Reviewer()
    text = "第一章 河边\n林安把最后一袋干粮分给了孩子。\n"
    text += "".join(f"第{n}章 山路\n山风吹过。\n" for n in range(2, 104))
    text += "林安决定留下。"
    with TestClient(create_app(tmp_path, model=model, samples=False)) as c:
        path, data = seed(c, text)
        data["selection"] = {"start": text.rindex("林安"), "end": text.rindex("林安") + 2}
        card = c.post(path + "/profile", json=data).json()
        assert card["engine"] == "model"
        assert [item["source"]["chapter"] for item in card["highlights"]] == [1]
        model.ready = False
        offline = c.post(path + "/profile", json=data).json()
        assert [item["source"]["chapter"] for item in offline["highlights"]] == [103]


def test_rollback_invalidates_portrait_based_on_a_later_alias_reveal(tmp_path, monkeypatch):
    class Images:
        mode = "local"

        async def generate(self, prompt):
            assert "蓝色长袍" in prompt
            return "data:image/png;base64,AA=="

    monkeypatch.setattr("backend.main.configured_service", Images)
    start = "阿宁穿蓝色长袍。\n林安救下阿兰。\n"
    text = start + "林安的别名是阿宁。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, data = seed(c, text)
        draw = {**data, "service": "local"}
        card = c.post(path + "/profile/portrait", json=draw).json()
        assert card["appearance"][0]["via"]["text"] == "林安的别名是阿宁。"
        assert card["image"]
        for rev, end in [(1, len(start)), (2, len(text))]:
            c.patch(
                path + "/progress", json={"revision": rev, "cursor": end, "confirm": True}
            ).raise_for_status()
            card = c.post(path + "/profile", json={**data, "revision": rev + 1}).json()
            assert not card["image"]
            assert bool(card["appearance"]) == (rev == 2)


def test_introductions_keep_titles_distinct_from_offices(tmp_path):
    story = "“林安公子，请留步。”\n来人正是河西盟现任盟主，林安！\n林安在家中排行老二。"
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, body = seed(c, story)
        card = c.post(path + "/profile", json=body).json()
        facts = {item["kind"]: item["value"] for item in card["identity"]}
        assert facts == {
            "姓名": "林安",
            "称谓": "公子",
            "身份": "盟主",
            "所属": "河西盟",
            "排行": "老二",
        }
