"""Controlled foreground planning on real, isolated SQLite snapshots. No model service."""

import asyncio
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.contracts import Span
from backend.reading_agent.tools.search import ReadingTools
from backend.storage import Store
from backend.text import decode
from scripts.eval_agent import load_story
from tests.agent.workflow import WorkflowStub


class FollowEdges(WorkflowStub):
    """Pick the next literal endpoint from the last observation, never from an answer key."""

    def __init__(self):
        super().__init__(steps=3, intent="chain")
        self.plans = []
        self.choices = []

    async def understand(self, data):
        plan = await super().understand(data)
        # The model copied a verb along with the name. This is in the question
        # but does not occur as a phrase in the visible book.
        plan["anchor"] = data["question"].split("的")[0]
        return plan

    async def act(self, data):
        self.plans.append(data)
        if not data["observations"]:
            return {"tool": "relations" if data["anchor"] else "search"}
        last = data["observations"][-1]
        for edge in last.get("links", []):
            if edge["subject"] == last["term"]:
                return {
                    "tool": "relations" if edge["predicate"] == "GIVE" else "search",
                    "term": edge["object"],
                    "source": edge["id"],
                }
        return {"tool": "finish"}

    async def analyze(self, data):
        return {"support": [[eid] for eid in data["joint_candidates"][0]]}

    async def reflect(self, data):
        self.choices.append(data)
        return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}


@pytest.mark.parametrize("entry", ["direct", "null", "selected"])
def test_seed_http_uses_visible_anchor_and_sourced_actions_after_rewind(
    tmp_path, monkeypatch, entry
):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    story, cases = load_story("seed")
    text = decode(story)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        book = client.post("/api/books", files={"file": ("test.txt", story)}).json()
        path = "/api/books/" + book["id"]
        for case in cases:
            book = (
                client.patch(
                    path + "/progress",
                    json={"revision": book["revision"], "cursor": case["cursor"], "confirm": True},
                )
                .raise_for_status()
                .json()
            )
            model = FollowEdges()
            client.app.state.agent.model = model
            request = {"revision": book["revision"], "question": case["question"]}
            a, b = case["selection"]
            if entry != "direct":
                request["selection"] = {"start": a, "end": b} if entry == "selected" else None
            result = client.post(path + "/ask", json=request).raise_for_status().json()
            assert result["engine"] == "model" and result["fallback"] is None
            assert [p["anchor"] for p in model.plans] == [text[a:b]] * 3
            steps = result["steps"]
            assert [s["tool"] for s in steps] == ["relations", "relations", "search"]
            assert steps[1]["source"] in steps[0]["ids"]
            assert steps[2]["source"] in steps[1]["ids"]
            assert result["status"] == ("EVIDENCE" if case["evidence"] else "INSUFFICIENT")
            assert len(model.choices) == int(bool(case["evidence"]))
            assert [[i["start"], i["end"]] for i in result["items"]] == case["evidence"]
            if not case["evidence"]:
                start, end = cases[0]["evidence"][-1]
                assert text[start:end] not in str(model.plans)
            for item in result["items"]:
                start, end = item["start"], item["end"]
                params = {"revision": book["revision"], "start": start, "end": end}
                source = client.get(path + "/source", params=params).raise_for_status().json()
                assert source["revision"] == result["revision"] == book["revision"]
                assert (source["start"], source["end"]) == (start, end)
                assert item["text"] == source["text"] == text[start:end]
                assert item["line"] == source["line"] and item["kind"] == "QUOTE"


@pytest.mark.parametrize("selected", [False, True])
def test_model_relation_root_reaches_past_recent_unrelated_edges(tmp_path, selected):
    noise = "程青把书交给海岚。\n" * 40
    first, second = "程青把木牌交给江河。", "江河把木牌转交给周宁。"
    text = noise + first + "\n第二章 送别\n" + second + "\n" + noise
    question = "程青把木牌交给谁，对方又转交给谁？"
    start = text.rindex("程青")
    selection = Span(start, start + 2) if selected else None
    store = Store(tmp_path, "test")
    with closing(store.db):
        key = store.add("test.txt", text.encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        changes = store.db.total_changes

        async def act(data):
            if not data["observations"]:
                return {"tool": "relations"}
            for edge in data["observations"][0]["links"]:
                if "木牌" in data["evidence"][edge["id"]]:
                    return {"tool": "relations", "source": edge["id"], "term": edge["object"]}
            return {"tool": "finish"}

        async def reflect(data):
            ids = [eid for eid, quote in data["evidence"].items() if "木牌" in quote]
            if not ids:
                return {"status": "INSUFFICIENT"}
            return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

        model = WorkflowStub(act=act, reflect=reflect, steps=2, intent="chain")
        result = asyncio.run(ReadingAgent(store, model).run(key, 1, selection, question))
        assert store.db.total_changes == changes
        assert result["fallback"] is None and result["engine"] == "model"
        assert [i["text"] for i in result["items"]] == [first, second]
        assert result["steps"][1]["source"] in result["steps"][0]["ids"]


@pytest.mark.parametrize("passive", [True, False])
def test_distant_handoffs_in_concurrent_same_title_books(tmp_path, passive):
    question = (
        "接过周衡手稿的人把它藏在哪里？" if passive else "从周衡手中接过手稿的人把它藏在哪里？"
    )
    store = Store(tmp_path, "test")
    with closing(store.db):

        async def act(data):
            await asyncio.sleep(0)
            if not data["observations"]:
                if passive:
                    assert data["anchor"] == "" and data["tools"] == ("search",)
                else:
                    assert data["anchor"] == "周衡"
                return {"tool": "search"}
            eid, quote = next((i, line) for i, line in data["evidence"].items() if "交给" in line)
            return {"tool": "search", "source": eid, "term": quote.split("交给")[1][:-1]}

        async def reflect(data):
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}

        model = WorkflowStub(act=act, reflect=reflect, steps=2, intent="chain")
        agent = ReadingAgent(store, model)

        async def ask(name):
            first = f"手稿由周衡交给{name}。" if passive else f"周衡把手稿交给{name}。"
            last = f"{name}把手稿藏在山洞。"
            text = first + "\n第二章 远行\n" + "河水上涨。\n" * 500 + last
            key = store.add("test.txt", text.encode())["id"]
            store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
            result = await agent.run(key, 1, None, question)
            assert result["book_id"] == key and result["fallback"] is None
            assert result["engine"] == "model"
            assert [i["text"] for i in result["items"]] == [first, last]
            assert result["steps"][1]["source"] in result["steps"][0]["ids"]

        async def both():
            await asyncio.gather(ask("沈岩"), ask("程露"))

        asyncio.run(both())


@pytest.mark.parametrize(
    "failure,status,code",
    [
        ("advance", 409, "SCOPE_CHANGED"),
        ("rewind", 409, "SCOPE_CHANGED"),
        ("delete", 404, "BOOK_NOT_FOUND"),
        ("storage", 503, "STORAGE_UNAVAILABLE"),
    ],
)
def test_scope_and_storage_failure_during_tool_stop_the_plan(
    tmp_path, monkeypatch, failure, status, code
):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    story, cases = load_story("seed")
    with TestClient(create_app(tmp_path, samples=False)) as client:
        store = client.app.state.store
        key = client.post("/api/books", files={"file": ("test.txt", story)}).json()["id"]
        marked = client.patch(
            f"/api/books/{key}/progress",
            json={"revision": 0, "cursor": cases[1]["cursor"], "confirm": True},
        ).raise_for_status()
        revision = marked.json()["revision"]
        model = FollowEdges()
        client.app.state.agent.model = model
        relations = ReadingTools.relations

        def interrupt(tools, **kwargs):
            hits = relations(tools, **kwargs)
            if failure == "storage":
                raise sqlite3.OperationalError
            if failure == "delete":
                store.delete(key)
            else:
                cursor = cases[0]["cursor"] if failure == "advance" else 0
                store.progress(key, Change(revision=revision, cursor=cursor, confirm=True))
            return hits

        monkeypatch.setattr(ReadingTools, "relations", interrupt)
        a, b = cases[1]["selection"]
        result = client.post(
            f"/api/books/{key}/ask",
            json={
                "revision": revision,
                "question": cases[1]["question"],
                "selection": {"start": a, "end": b},
            },
        )
        assert result.status_code == status and result.json() == {"code": code}
        assert len(model.plans) == 1 and not model.choices
