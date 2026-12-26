"""HTTP contract for local clients using a term or a precise selection."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.main import Change, create_app

URL = "/api/agent/ask"
READ = "🌧陆桥回到港口。\n陆桥把信交给苏禾。\n苏禾把信交给沈舟。"
TAIL = "\n陆桥见到了林雨。"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("ENABLE_INFERENCE", raising=False)
    with TestClient(create_app(tmp_path, samples=False)) as http:
        yield http


@pytest.fixture
def body(client):
    book = client.post("/api/books", files={"file": ("demo.txt", (READ + TAIL).encode())}).json()
    state = client.patch(
        f"/api/books/{book['id']}/progress",
        json={"revision": 0, "cursor": len(READ), "confirm": True},
    ).json()
    return {
        "book_id": book["id"],
        "revision": state["revision"],
        "question": "陆桥把信交给谁，对方又交给谁？",
        "term": "陆桥",
    }


def test_term_reuses_reader_workflow_and_returns_trace(client, body):
    path = f"/api/books/{body['book_id']}"
    res = client.post(URL, json=body)
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    result = res.json()
    selection = result.pop("selection")
    start = READ.rindex("陆桥")
    assert selection == {"start": start, "end": start + 2}
    assert client.post(path + "/find", json={"revision": 1, "term": "陆桥"}).json() == {
        "selection": selection
    }
    old = {"revision": 1, "selection": selection, "question": body["question"]}
    assert result == client.post(path + "/ask", json=old).json()
    assert result["status"] == "RAW_ONLY" and result["engine"] == "rules"
    assert [i["text"] for i in result["items"]] == READ.splitlines()[1:]
    assert result["steps"][1]["source"] in result["steps"][0]["ids"]
    assert result["cursor"] == len(READ)
    assert "林雨" not in res.text
    assert client.get("/api/books").json()[0]["revision"] == 1


def test_position_and_future_question(client, body):
    del body["term"]
    body.update(selection={"start": 1, "end": 3}, question="上次提到他是什么时候？")
    result = client.post(URL, json=body).json()
    assert result["selection"] == body["selection"]
    assert result["status"] == "INSUFFICIENT" and not result["items"]
    result = client.post(URL, json={**body, "question": "他的结局是什么？"}).json()
    assert result["intent"] == "abstain" and not result["steps"] and not result["items"]


def test_term_never_probes_unread_text_and_honors_rollback(client, body):
    for term in ("林雨", "并不存在"):
        res = client.post(URL, json={**body, "term": term})
        assert res.status_code == 404 and res.json() == {"code": "TERM_NOT_FOUND"}
    res = client.post(URL, json={**body, "book_id": "unknown"})
    assert res.status_code == 404 and res.json() == {"code": "BOOK_NOT_FOUND"}
    path = f"/api/books/{body['book_id']}/progress"
    for rev, cursor in [(1, len(READ + TAIL)), (2, len(READ))]:
        assert client.patch(
            path, json={"revision": rev, "cursor": cursor, "confirm": True}
        ).is_success
        old = client.post(URL, json={**body, "revision": rev, "term": "林雨"})
        assert old.status_code == 409 and old.json() == {"code": "SCOPE_CHANGED"}
        current = client.post(URL, json={**body, "revision": rev + 1, "term": "林雨"})
        assert current.status_code == (200 if rev == 1 else 404)


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"term": "陆 桥"},
        {"term": "a" * 25},
        {"term": ""},
        {"term": "陆桥", "question": "   "},
        {"term": "陆桥", "question": "问" * 201},
        {"term": "陆桥", "revision": True},
        {"term": "陆桥", "cursor": 999},
        {"term": "陆桥", "selection": {"start": 1, "end": 3}},
        {"selection": {"start": -1, "end": 1}},
        {"selection": {"start": len(READ), "end": len(READ) + 2}},
    ],
)
def test_invalid_input(client, body, patch):
    del body["term"]
    assert client.post(URL, json={**body, **patch}).status_code == 422


def test_model_failure_uses_same_local_fallback(client, body):
    async def plan(payload):
        assert payload["anchor"] == "陆桥"
        raise TimeoutError

    client.app.state.agent.model = SimpleNamespace(ready=True, plan=plan)
    result = client.post(URL, json=body).json()
    assert result["engine"] == "rules" and result["fallback"] == "timeout"
    assert len(result["items"]) == 2


@pytest.mark.parametrize("rollback", [True, False])
def test_selection_rechecked_after_model_call(client, body, rollback):
    async def choose(payload):
        assert "林雨" not in str(payload)
        if rollback:
            client.app.state.store.progress(
                body["book_id"], Change(revision=1, cursor=0, confirm=True)
            )
        # Candidate IDs depend on retrieval order, including which index is in use.
        selected = next(i for i, text in payload["evidence"].items() if "交给苏禾" in text)
        return {"status": "EVIDENCE", "items": [{"id": selected, "kind": "QUOTE"}]}

    client.app.state.agent.model = SimpleNamespace(ready=True, choose=choose)
    res = client.post(URL, json={**body, "question": "陆桥把信交给谁？"})
    if rollback:
        assert res.status_code == 409 and res.json() == {"code": "SCOPE_CHANGED"}
    else:
        result = res.json()
        assert result["engine"] == "model" and result["status"] == "EVIDENCE"
        assert result["items"][0]["text"] == READ.splitlines()[1]


def test_openapi_documents_both_variants(client):
    spec = client.get("/openapi.json").json()["paths"][URL]["post"]
    schemas = spec["requestBody"]["content"]["application/json"]["schema"]["anyOf"]
    assert {s["$ref"].split("/")[-1] for s in schemas} == {"AskByTerm", "AskBySelection"}
    assert spec["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/AgentReply"
    )
