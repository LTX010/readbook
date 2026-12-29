"""Exercise the bounded agent without loading weights or contacting a server."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.contracts import Span
from backend.reading_agent.guardrails.budget import MAX_CHARS, MAX_QUOTES, MAX_STEPS
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store
from backend.text import Problem
from tests.agent.workflow import WorkflowStub

PREFIX = "苏禾回到雾港。\n陆桥把信交给苏禾。\n苏禾把信交给沈舟。"
HIDDEN = "\n沈舟揭开了密信的秘密。"
POS = PREFIX.index("陆桥")
QUESTION = "陆桥把信交给了谁，对方又转交给谁？"
FIRST = {"tool": "relations"}
FOLLOW = {"tool": "relations", "source": "E1", "term": "苏禾"}
FINISH = {"tool": "finish"}


def answer(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": eid, "kind": "QUOTE"} for eid in ids],
    }


class Script(WorkflowStub):
    def __init__(self, *actions, result=None):
        super().__init__(steps=min(3, max(1, len(actions))))
        self.actions = iter(actions)
        self.result = result
        self.requests = []

    async def act(self, data):
        self.requests.append(data)
        return next(self.actions)

    async def reflect(self, data):
        assert self.result is not None, "Unexpected selection"
        self.requests.append(data)
        return self.result


@pytest.fixture
def book(tmp_path):
    store = Store(tmp_path, "test")
    key = store.add("secret-title.txt", (PREFIX + HIDDEN).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(PREFIX), confirm=True))
    try:
        yield store, key
    finally:
        store.db.close()


def ask(book, model, question=QUESTION):
    store, key = book
    agent = ReadingAgent(store, model)
    return asyncio.run(agent.run(key, 1, Span(POS, POS + 2), question))


def test_offline_branching_and_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    text = PREFIX + "\n陆桥把信交给张三。" + HIDDEN
    with TestClient(create_app(tmp_path, samples=False)) as client:
        key = client.post("/api/books", files={"file": ("b.txt", text.encode())}).json()["id"]
        path = "/api/books/" + key

        def query(rev, cursor):
            res = client.patch(
                path + "/progress", json={"revision": rev, "cursor": cursor, "confirm": True}
            )
            return client.post(
                path + "/ask",
                json={
                    "revision": res.json()["revision"],
                    "selection": {"start": POS, "end": POS + 2},
                    "question": QUESTION,
                },
            ).json()

        result = query(0, text.index(HIDDEN))
        assert result["engine"] == "rules" and result["intent"] == "chain"
        # The most recent recipient has no outgoing edge. Try the earlier one.
        assert [s["source"] for s in result["steps"]] == ["", "E1", "E2"]
        assert [i["text"] for i in result["items"]] == PREFIX.splitlines()[1:]
        result = query(1, PREFIX.index("苏禾把"))
        assert result["status"] == "INSUFFICIENT" and not result["items"]
        assert "沈舟" not in str(result)


@pytest.mark.parametrize("who", ["苏禾", "林青"])
def test_http_decisions_follow_observed_person(tmp_path, who, monkeypatch):
    """Use the real SGLang adapter and vary the action on the second turn."""
    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")
    prefix = f"{who}回到雾港。\n陆桥把信交给{who}。"
    store = Store(tmp_path, "test")
    key = store.add("secret-title.txt", (prefix + HIDDEN).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(prefix), confirm=True))
    seen = []

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        schema = body["response_format"]["json_schema"]["name"]
        seen.append(schema)
        assert "秘密" not in str(data) and "secret-title" not in str(data)
        if schema == "TaskPlan":
            assert "evidence" not in data
            response = {
                "anchor": "陆桥",
                "intent": "chain",
                "goals": ["收信人", "收信人此前的出现位置"],
            }
        else:
            assert len(data["evidence"]) <= MAX_QUOTES
            assert sum(map(len, data["evidence"].values())) <= MAX_CHARS
            steps = data["observations"]
            if schema == "Analysis":
                response = {"support": [["E1"], ["E2"]]}
            elif schema == "Reflection":
                assert data["evidence"]["E1"] == prefix.splitlines()[1]
                assert data["evidence"]["E2"] == prefix.splitlines()[0]
                response = answer("E1", "E2")
            elif not steps:
                assert data["evidence"] == {}
                response = FIRST
            else:
                edge = steps[0]["links"][0]
                response = {
                    "tool": "first" if edge["object"] == "苏禾" else "previous",
                    "source": edge["id"],
                    "term": edge["object"],
                }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(response)}}]}
        )

    async def run():
        model = Model()
        await model.close()
        model.client = httpx.AsyncClient(
            base_url="http://127.0.0.1:30000/v1/", transport=httpx.MockTransport(respond)
        )
        model.ready = True
        try:
            return await ReadingAgent(store, model).run(
                key, 1, Span(POS, POS + 2), "收信人之前在哪里出现过？"
            )
        finally:
            assert model.front == 0
            await model.close()

    try:
        result = asyncio.run(run())
        assert seen == ["TaskPlan", "ToolAction", "ToolAction", "Analysis", "Reflection"]
        assert result["engine"] == "model" and result["status"] == "EVIDENCE"
        assert [s["tool"] for s in result["steps"]] == [
            "relations",
            "first" if who == "苏禾" else "previous",
        ]
        assert [i["text"] for i in result["items"]] == prefix.splitlines()
        assert all(set(s) == {"tool", "ids", "source"} for s in result["steps"])
    finally:
        store.db.close()


@pytest.mark.parametrize(
    "action",
    [
        {"tool": "open_file"},
        {"tool": "search", "cursor": 999},
        {"tool": "finish", "explanation": "秘密"},
        {"tool": "search", "source": "E9", "term": "苏禾"},
        {"tool": "first", "source": "E1", "term": "沈舟"},
        {"tool": "first", "term": "秘密"},
        {"tool": "finish", "source": "E1"},
    ],
)
def test_forbidden_actions_stop_without_rule_retry(book, action):
    script = Script(FIRST, action)
    result = ask(book, script)
    assert len(script.requests) == 2
    assert not result["fallback"] and result["engine"] == "model"
    assert not result["items"] and result["status"] == "INSUFFICIENT"
    assert len(result["steps"]) == 1
    assert "秘密" not in str(result)


@pytest.mark.parametrize("ids", [("E9",), ("E1", "E1")])
def test_reject_invalid_final_ids(book, ids):
    result = ask(book, Script(FIRST, FOLLOW, FINISH, result=answer(*ids)))
    assert not result["fallback"] and result["engine"] == "model"
    assert result["status"] == "INSUFFICIENT" and not result["items"]


def test_stop_conditions_and_budget(book):
    script = Script()
    assert ask(book, script, "他的结局是什么？")["items"] == []
    assert not script.requests
    assert ask(book, Script(FINISH))["status"] == "INSUFFICIENT"
    position = Script({"tool": "first"}, result=answer("E1"))
    assert ask(book, position, "第一次出现在哪里？")["items"]

    class Replan(Script):
        async def reflect(self, data):
            if data["can_replan"]:
                return {
                    "status": "REPLAN",
                    "gap": "missing_link",
                    "need": "核实后续交接",
                    "missing_goal": 1,
                    "source": "E1",
                }
            return await super().reflect(data)

    script = Replan(
        FIRST, FOLLOW, {"tool": "search"}, {**FOLLOW, "tool": "person"}, result=answer()
    )
    result = ask(book, script)
    assert len(result["steps"]) == MAX_STEPS and result["tools"].count("replan") == 1
    assert [p["remaining"] for p in script.requests[:4]] == [4, 3, 2, 1]
    assert result["engine"] == "model" and result["status"] == "INSUFFICIENT"


def test_complex_positional_question_still_plans(book):
    script = Script(FIRST, {**FOLLOW, "tool": "first"}, FINISH, result=answer("E1", "E2"))
    result = ask(book, script, "陆桥把信交给谁，对方第一次出现在哪里？")
    assert result["engine"] == "model"
    assert [step["tool"] for step in result["steps"]] == ["relations", "first"]
    assert result["items"][0]["text"] == PREFIX.splitlines()[0]


def test_model_position_lookup_excludes_unfinished_dialogue(book):
    store, _ = book
    prefix = "陆桥说：“信是"
    key = store.add("story.txt", (prefix + "我写的。”").encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(prefix), confirm=True))
    script = Script({"tool": "first"}, FINISH, result=answer())
    result = asyncio.run(ReadingAgent(store, script).run(key, 1, Span(0, 2), "他第一次说过什么？"))
    assert script.requests[1]["evidence"] == {}
    assert result["items"] == []


def test_search_retargets_across_distant_passages_and_caps_evidence(book):
    store, _ = book
    text = "陆桥帮助苏禾。\n" + "天色渐暗。\n" * 500 + "苏禾说：“开船了。”\n"
    text += ("苏禾望着海面。" + "浪" * 400 + "。\n") * 20
    key = store.add("story.txt", (text + HIDDEN).encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    q = "陆桥帮助了谁？对方说过什么？"

    async def run(model=None):
        return await ReadingAgent(store, model).run(key, 1, Span(0, 2), q)

    local = asyncio.run(run())
    assert [s["tool"] for s in local["steps"]] == ["relations", "search"]
    assert local["items"][1]["text"] == "苏禾说：“开船了。”"
    script = Script(FIRST, {**FOLLOW, "tool": "search"}, FINISH, result=answer("E1"))
    result = asyncio.run(run(script))
    assert result["engine"] == "model"
    evidence = script.requests[-1]["evidence"]
    assert len(evidence) <= MAX_QUOTES and sum(map(len, evidence.values())) <= MAX_CHARS
    assert "苏禾说：“开船了。”" in evidence.values() and "秘密" not in str(evidence)


def test_rollback_during_planning_stops_before_followup(book):
    store, key = book

    class Rollback(Script):
        async def act(self, data):
            if data["observations"]:
                store.progress(key, Change(revision=1, cursor=0, confirm=True))
            return await super().act(data)

    script = Rollback(FIRST, FOLLOW)
    with pytest.raises(Problem) as error:
        ask(book, script)
    assert error.value.status == 409 and len(script.requests) == 2


def test_deadline_covers_planning(book, monkeypatch):
    class Slow(Script):
        async def act(self, data):
            await asyncio.sleep(1)

    monkeypatch.setattr("backend.agent.REQUEST_SECONDS", 0.02)
    result = ask(book, Slow())
    assert result["engine"] == "rules" and result["fallback"] == "timeout"
