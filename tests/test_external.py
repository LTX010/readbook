"""Exercise the opt-in provider without network access or real credentials."""

import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reading_agent.llm.external import ExternalModel, load_external_model
from backend.reading_agent.llm.sglang import Model

BASE = "https://gateway.example.test/team/v1/"
KEY = "fixture-only-credential"
NAME = "test-model"
READ = "陆桥把信交给苏禾。\n苏禾把信交给沈舟。"
HIDDEN = "\n沈舟发现了密室。"


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    for key in ("ENABLE_INFERENCE", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(key, raising=False)


def enable(monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "external")
    monkeypatch.setenv("LLM_BASE_URL", BASE)
    monkeypatch.setenv("LLM_API_KEY", KEY)
    monkeypatch.setenv("LLM_MODEL", NAME)


def prepare(c):
    book = c.post("/api/books", files={"file": ("private.txt", (READ + HIDDEN).encode())}).json()
    path = f"/api/books/{book['id']}"
    assert c.patch(
        path + "/progress", json={"revision": 0, "cursor": len(READ), "confirm": True}
    ).is_success
    return path, {
        "revision": 1,
        "selection": {"start": 0, "end": 2},
        "question": "陆桥把信交给谁，对方又交给谁？",
    }


def reply(item):
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(item)}}]})


def test_foreground_only_and_multi_step(tmp_path, monkeypatch, caplog):
    enable(monkeypatch)
    requests = []

    async def handle(transport, request):
        requests.append(request)
        assert request.method == "POST" and str(request.url) == BASE + "chat/completions"
        assert request.headers["authorization"] == "Bearer " + KEY
        body = json.loads(request.content)
        assert body["model"] == NAME and body["stream"] is False
        assert body["response_format"] == {"type": "json_object"}
        system, user = body["messages"]
        data = json.loads(user["content"])
        assert data["anchor"] == "陆桥"
        assert not any(s in str(data) for s in ("密室", "private.txt", KEY, "book_id"))
        if len(requests) == 1:
            assert "evidence" not in data
            return reply({"intent": "chain", "goals": ["收信人", "下一位收信人"], "anchor": "陆桥"})
        if len(requests) == 2:
            assert not data["evidence"]
            return reply({"tool": "relations"})
        if len(requests) == 3:
            edge = data["observations"][0]["links"][0]
            return reply({"tool": "relations", "source": edge["id"], "term": edge["object"]})
        if len(requests) == 4:
            assert "alternatives" in system["content"] and "context" in system["content"]
            assert data["origins"]["E2"] == [["E1"]]
            return reply({"support": [["E1"], ["E2"]]})
        assert data["support"] == [["E1"], ["E2"]]
        assert "INSUFFICIENT" in system["content"]
        assert set(data["evidence"].values()) == set(READ.splitlines())
        return reply(
            {
                "status": "EVIDENCE",
                "items": [{"id": eid, "kind": "QUOTE"} for eid in data["evidence"]],
            }
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, body = prepare(c)
        model = c.app.state.agent.model
        health = c.get("/api/health").json()
        assert health["external"] and health["model"]
        for _ in range(80):
            status = c.get(path + "/analysis?revision=1").json()
            if status["done"]:
                break
            time.sleep(0.025)
        assert status["external"] and status["done"] == status["total"] > 0
        assert c.app.state.store.pipeline.endswith("-rules")
        blocked = c.post(path + "/ask", json={**body, "question": "他的结局是什么？"})
        assert blocked.json()["status"] == "INSUFFICIENT"
        assert not requests
        answer = c.post(path + "/ask", json=body).json()
        assert answer["engine"] == "model" and answer["fallback"] is None
        assert [i["text"] for i in answer["items"]] == READ.splitlines()
        assert len(requests) == 5
        assert KEY not in str((answer, health, status, caplog.text))
    assert model.client.is_closed


@pytest.mark.parametrize(
    "failure,reason",
    [
        ("timeout", "timeout"),
        ("rate", "unavailable"),
        ("redirect", "unavailable"),
        ("broken", "invalid_response"),
        ("bad_tool", "invalid_action"),
        ("bad_id", "invalid_selection"),
    ],
)
def test_provider_errors_do_not_retry_forbidden_actions(
    tmp_path, monkeypatch, caplog, failure, reason
):
    enable(monkeypatch)
    calls = []

    async def handle(transport, request):
        calls.append(request)
        if failure == "timeout":
            raise httpx.ReadTimeout(KEY)
        if failure == "rate":
            return httpx.Response(429, text=KEY)
        if failure == "redirect":
            return httpx.Response(307, headers={"Location": "https://elsewhere.example/"})
        if failure in {"bad_tool", "bad_id"} and len(calls) == 1:
            return reply({"intent": "search", "goals": ["收信人"]})
        if failure == "bad_tool":
            return reply({"tool": "search", "source": "E8", "term": "未知"})
        if failure == "bad_id":
            if len(calls) == 2:
                return reply({"tool": "relations"})
            if len(calls) == 3:
                return reply({"support": [["E1"]]})
            return reply({"status": "EVIDENCE", "items": [{"kind": "QUOTE", "id": "E8"}]})
        return reply({"answer": KEY})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path, body = prepare(c)
        result = c.post(path + "/ask", json=body).json()
        if failure in {"bad_tool", "bad_id"}:
            assert result["engine"] == "model" and result["fallback"] is None
            assert result["status"] == "INSUFFICIENT" and not result["items"]
        else:
            assert result["engine"] == "rules" and result["fallback"] == reason
            assert [i["text"] for i in result["items"]] == READ.splitlines()
        assert KEY not in str(result) and KEY not in caplog.text
        assert len(calls) == {"bad_id": 4, "bad_tool": 2}.get(failure, 1)


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize(
    "analysis,blocked",
    [
        ({"support": [["E9"]], "context": None}, True),
        ({"support": [["E9"]], "explanation": "extra"}, True),
        ({"support": [["E1"]], "alternatives": [[["E9"]]], "context": None}, True),
        ({"support": None, "context": ["E9"]}, True),
        ({"support": [["E1"]], "context": None}, False),
    ],
)
def test_unregistered_id_takes_priority_over_format_error(
    tmp_path, monkeypatch, direct, analysis, blocked
):
    enable(monkeypatch)
    responses = iter(
        [
            {"intent": "search", "goals": ["收信人"], "anchor": "陆桥"},
            {"tool": "relations"},
            analysis,
        ]
    )

    async def handle(transport, request):
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        result = next(responses)
        if result is analysis:
            assert list(data["evidence"]) == ["E1"]
        return reply(result)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        path, body = prepare(client)
        if direct:
            del body["selection"]
        out = client.post(path + "/ask", json=body).json()
    if blocked:
        assert out["status"] == "INSUFFICIENT" and not out["items"]
        assert out["engine"] == "model" and out["fallback"] is None
    else:
        assert out["engine"] == "rules" and out["fallback"] == "invalid_response"
        assert out["status"] == "RAW_ONLY"


def test_private_file_and_explicit_opt_in(tmp_path, monkeypatch):
    config = tmp_path / "llm.local.toml"
    config.write_text(f'base_url="{BASE}"\napi_key="{KEY}"\nmodel="{NAME}"\n', encoding="utf-8-sig")
    monkeypatch.setattr("backend.main.ROOT", tmp_path)
    monkeypatch.delenv("SGLANG_BASE_URL", raising=False)

    async def probe(self):
        self.ready = False

    monkeypatch.setattr(Model, "probe", probe)
    with TestClient(create_app(tmp_path, samples=False)) as c:
        assert not c.get("/api/health").json()["external"]
        assert isinstance(c.app.state.agent.model, Model)
    monkeypatch.setenv("ENABLE_INFERENCE", "external")
    with TestClient(create_app(tmp_path, samples=False)) as c:
        model = c.app.state.agent.model
        assert isinstance(model, ExternalModel)
        assert model.name == NAME and str(model.client.base_url) == BASE
        assert model.client.headers["Authorization"] == f"Bearer {KEY}"
    monkeypatch.setenv("LLM_BASE_URL", "https://other.example")
    with pytest.raises(ValueError, match="api_key"):
        load_external_model(config)


@pytest.mark.parametrize(
    "base",
    [
        "http://external.example",
        "https://",
        "https://user:pass@example.com",
        "https://example.com/v1?key=bad",
        "https://example.com/v1#fragment",
    ],
)
def test_invalid_endpoint_does_not_expose_configuration(base):
    with pytest.raises(ValueError) as error:
        ExternalModel(base_url=base, api_key=KEY, model=NAME)
    assert base not in str(error.value) and KEY not in str(error.value)


def test_invalid_credentials_rejected_without_echo():
    with pytest.raises(ValueError) as error:
        ExternalModel(base_url=BASE, api_key=KEY + "\r\nx", model=NAME)
    assert KEY not in str(error.value)


def test_loopback_gateway_supports_http():
    model = ExternalModel(base_url="http://127.0.0.1:9000/v1", api_key=KEY, model=NAME)
    asyncio.run(model.close())


def test_external_model_can_rewrite_search_without_exposing_terms_in_ask(tmp_path, monkeypatch):
    enable(monkeypatch)
    calls = []

    async def handle(transport, request):
        body = json.loads(request.content)
        system, user = body["messages"]
        data = json.loads(user["content"])
        assert "密室" not in str(data)
        calls.append(data)
        if len(calls) == 1:
            return reply({"intent": "search", "anchor": "陆桥", "goals": ["收信人"]})
        if len(calls) == 2:
            assert "query_terms" in system["content"]
            return reply({"tool": "search", "query_terms": ["原文同义词", "交给"]})
        assert "原文同义词" not in str(data)
        assert data["observations"][0]["new_ids"] and data["observations"][0]["rewritten"]
        eid = next(i for i, line in data["evidence"].items() if line.startswith("陆桥"))
        if len(calls) == 3:
            return reply({"support": [[eid]]})
        return reply({"status": "EVIDENCE", "items": [{"id": eid, "kind": "QUOTE"}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        path, body = prepare(client)
        result = client.post(path + "/ask", json={**body, "question": "陆桥把信交给谁？"}).json()
    assert len(calls) == 4 and result["engine"] == "model" and result["fallback"] is None
    assert [q["text"] for q in result["items"]] == [READ.splitlines()[0]]
    assert "原文同义词" not in str(result) and "query_terms" not in str(result)
    assert set(result["steps"][0]) == {"tool", "source", "ids"}
