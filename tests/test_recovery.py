"""Exercise connection changes and the durable queue with an in-memory transport."""

import asyncio
import json
import sqlite3
import threading
import time
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.reading_agent.llm.sglang import Model

TEXT = "林安把信交给程青。"
EDGE = {"id": "E1", "subject": "林安", "predicate": "GIVE", "object": "程青"}


def wait_for(read, expected):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        status = read()
        if expected.items() <= status.items():
            return status
        time.sleep(0.02)
    pytest.fail(f"Expected {expected}, last response: {status}")


def mark(client):
    book = client.post("/api/books", files={"file": ("a.txt", TEXT.encode())}).json()
    path = "/api/books/" + book["id"]
    client.patch(
        path + "/progress", json={"revision": 0, "cursor": len(TEXT), "confirm": True}
    ).raise_for_status()
    return path


def adapter(monkeypatch, respond):
    monkeypatch.setenv("MODEL_NAME", "test")
    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")
    monkeypatch.setattr("backend.reading_agent.llm.sglang.PROBE_INTERVAL", 0.05)
    model = Model()
    asyncio.run(model.close())
    model.client = httpx.AsyncClient(
        base_url="http://127.0.0.1:30000/v1/", transport=httpx.MockTransport(respond)
    )
    return model


def test_disabled_is_not_an_outage(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "0")
    with TestClient(create_app(tmp_path, samples=False)) as c:
        path = mark(c)
        assert c.get("/api/health").json()["model_state"] == "disabled"
        wait_for(
            lambda: c.get(path + "/analysis?revision=1").json(),
            {"model": False, "model_state": "disabled", "done": 1},
        )


def test_default_local_server_unavailable_uses_rules(tmp_path, monkeypatch):
    for key in ("ENABLE_INFERENCE", "SGLANG_BASE_URL", "MODEL_NAME"):
        monkeypatch.delenv(key, raising=False)

    async def offline(self, request):
        assert request.method == "GET"
        assert str(request.url) == "http://127.0.0.1:30000/v1/models"
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", offline)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        wait_for(
            lambda: client.get("/api/health").json(),
            {
                "agent_version": "v2",
                "model_state": "unavailable",
                "model": False,
                "external": False,
            },
        )
        path = mark(client)
        answer = (
            client.post(
                path + "/ask",
                json={
                    "revision": 1,
                    "question": "和谁有关系？",
                    "selection": {"start": 0, "end": 2},
                },
            )
            .raise_for_status()
            .json()
        )
        assert (answer["engine"], answer["status"]) == ("rules", "RAW_ONLY")
        assert answer["items"][0]["text"] == TEXT
        assert client.get(path + "/analysis?revision=1").json()["agent_version"] == "v2"


def test_disconnect_and_resume_without_manual_retry(tmp_path, monkeypatch):
    start = threading.Event()
    online = threading.Event()
    calls = []
    disconnect = threading.Event()

    async def respond(req):
        if req.method == "GET":
            while not start.is_set():
                await asyncio.sleep(0.01)
            if not online.is_set():
                raise httpx.ConnectError("offline")
            return httpx.Response(200, json={"data": [{"id": "test"}]})
        calls.append(req.method)
        if len(calls) == 1:
            while not disconnect.is_set():
                await asyncio.sleep(0.01)
            online.clear()
            raise httpx.ConnectError("disconnected during extraction")
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"items":[]}'}}]})

    with TestClient(create_app(tmp_path, adapter(monkeypatch, respond), samples=False)) as c:
        path = mark(c)

        def status():
            return c.get(path + "/analysis?revision=1").json()

        assert status()["model_state"] == "connecting"
        start.set()
        wait_for(status, {"model_state": "unavailable", "model": False, "total": 1})
        assert not calls
        online.set()
        wait_for(status, {"model_state": "ready", "model": True})
        disconnect.set()
        wait_for(status, {"model_state": "unavailable", "done": 0, "failed": 0})
        assert calls == ["POST"]
        answer = c.post(
            path + "/ask",
            json={"revision": 1, "question": "和谁有关系？", "selection": {"start": 0, "end": 2}},
        ).json()
        assert answer["engine"] == "rules" and answer["items"][0]["text"] == TEXT
        assert c.get(path + "/source?revision=1&start=0&end=2").json()["text"] == "林安"
        online.set()
        wait_for(status, {"model_state": "ready", "done": 1, "failed": 0})
        assert calls == ["POST", "POST"]


@pytest.mark.parametrize("interrupted", [True, False], ids=["restart", "invalid_evidence"])
def test_failure_retry_and_writeback(tmp_path, monkeypatch, interrupted):
    started = threading.Event()
    attempts = []

    async def respond(req):
        if req.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "test"}]})
        attempts.append(req.method)
        if interrupted and len(attempts) == 1:
            started.set()
            await asyncio.Event().wait()
        if len(attempts) == 1:
            content = json.dumps({"items": [{**EDGE, "id": "E99"}]})
        elif len(attempts) == 2:
            content = "invalid"
        else:
            content = json.dumps({"items": [EDGE, EDGE]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    if interrupted:
        with TestClient(create_app(tmp_path, adapter(monkeypatch, respond), samples=False)) as c:
            path = mark(c)
            assert started.wait(3)
    with TestClient(create_app(tmp_path, adapter(monkeypatch, respond), samples=False)) as c:
        if not interrupted:
            path = mark(c)

        def status():
            return c.get(path + "/analysis?revision=1").json()

        wait_for(status, {"failed": 1, "done": 0})
        assert len(attempts) == 2
        with closing(sqlite3.connect(tmp_path / "reader.sqlite")) as db:
            assert not db.execute("SELECT 1 FROM facts").fetchall()
        assert c.post(path + "/analysis/retry", json={"revision": 0}).status_code == 409
        assert status()["failed"] == 1
        response = c.post(path + "/analysis/retry", json={"revision": 1})
        assert response.status_code == 202 and response.json()["failed"] == 0
        wait_for(status, {"done": 1, "failed": 0})
        assert len(attempts) == 3
    with closing(sqlite3.connect(tmp_path / "reader.sqlite")) as db:
        assert db.execute("SELECT subject,object FROM facts").fetchall() == [("林安", "程青")]


@pytest.mark.parametrize("failure", ["timeout", "503"])
def test_transport_failure_degrades_until_probe_recovers(tmp_path, monkeypatch, failure):
    offline = threading.Event()

    async def respond(req):
        if req.method == "GET":
            if offline.is_set():
                return httpx.Response(503)
            return httpx.Response(200, json={"data": [{"id": "test"}]})
        if json.loads(req.content)["response_format"]["json_schema"]["name"] == "Links":
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"items":[]}'}}]})
        offline.set()
        if failure == "timeout":
            raise httpx.ReadTimeout("no response")
        return httpx.Response(503)

    with TestClient(create_app(tmp_path, adapter(monkeypatch, respond), samples=False)) as c:
        path = mark(c)

        def health():
            return c.get("/api/health").json()

        wait_for(health, {"model_state": "ready"})
        question = {"revision": 1, "question": "和谁有关系？", "selection": {"start": 0, "end": 2}}
        response = c.post(path + "/ask", json=question).json()
        assert response["fallback"] == ("timeout" if failure == "timeout" else "unavailable")
        assert response["engine"] == "rules" and response["items"][0]["text"] == TEXT
        assert health()["model_state"] == "unavailable"
        assert c.post(path + "/ask", json=question).json()["fallback"] is None
        offline.clear()
        wait_for(health, {"model_state": "ready"})
