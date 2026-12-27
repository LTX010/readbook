"""Scripted HTTP replies test the model path without contacting a server."""

import json

import httpx
from fastapi.testclient import TestClient

from backend.main import create_app
from scripts.eval_agent import CountedModel, evaluate


def test_explicit_legacy_uses_original_model_protocol(tmp_path, monkeypatch):
    async def send(self, request, **kwargs):
        assert (request.url.scheme, request.url.host, request.url.port) == (
            "http",
            "127.0.0.1",
            30000,
        )
        if request.url.path == "/v1/models":
            return httpx.Response(200, request=request, json={"data": [{"id": "fixture"}]})
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        assert "晚班车" not in str(data)
        schema = body["response_format"]["json_schema"]["name"]
        if schema == "Links":
            result = {"items": []}
        elif schema == "Action":
            steps = data["observations"]
            if not steps:
                result = {"tool": "relations"}
            elif len(steps) == 1 and steps[0]["ids"]:
                result = {"tool": "relations", "source": steps[0]["ids"][0], "term": "江岚"}
            else:
                result = {"tool": "finish"}
        else:
            assert schema == "Answer"
            ids = data["evidence"]
            if len(ids) == 2 and "车票" in data["question"]:
                result = {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}
            else:
                result = {"status": "INSUFFICIENT", "items": []}
        response = {"choices": [{"message": {"content": json.dumps(result)}}]}
        return httpx.Response(200, request=request, json=response)

    monkeypatch.setenv("MODEL_NAME", "fixture")
    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setenv("AGENT_VERSION", "legacy")
    model = CountedModel()
    with TestClient(create_app(tmp_path, model=model, samples=False)) as client:
        report = evaluate(client, model)
    assert report["passed"], report
    assert report["model"] == "fixture"
    assert report["agent_version"] == "legacy"
    assert report["model_calls"].keys() == {"plan", "choose", "extract"}
    for entry in ("direct", "selected"):
        first, second = report["pairs"][1][entry]["steps"]
        assert second["source"] in first["ids"]


def test_explicit_v2_uses_scoped_schemas_and_replans(tmp_path, monkeypatch):
    async def send(self, request, **kwargs):
        assert (request.url.scheme, request.url.host, request.url.port) == (
            "http",
            "127.0.0.1",
            30000,
        )
        if request.url.path == "/v1/models":
            return httpx.Response(200, request=request, json={"data": [{"id": "fixture"}]})
        body = json.loads(request.content)
        data = json.loads(body["messages"][1]["content"])
        assert "晚班车" not in str(data)
        schema = body["response_format"]["json_schema"]
        name = schema["name"]
        fields = schema["schema"].get("properties", {})
        if name == "Links":
            result = {"items": []}
        elif name == "TaskPlan":
            assert "evidence" not in data
            result = {"intent": "chain", "goals": ["交接"], "anchor": "周柠"}
        elif name == "ToolAction":
            actions = ["search", "person", "relations", "memory"]
            if not data["observations"]:
                assert set(fields) == {"tool"}
                assert fields["tool"]["enum"] == [*actions, "finish"]
                result = {"tool": "relations"}
            else:
                assert data["replan_source"] == "E1"
                root, follow = schema["schema"]["anyOf"]
                assert root["properties"]["tool"]["enum"] == ["finish"]
                assert follow["required"] == ["tool", "source", "term"]
                assert follow["properties"]["tool"]["enum"] == actions
                assert follow["properties"]["source"]["enum"] == ["E1"]
                result = {"tool": "relations", "source": "E1", "term": "江岚"}
        elif name == "Analysis":
            ids = list(data["evidence"])
            assert fields["support"]["items"]["items"]["enum"] == ids
            assert fields["support"]["items"]["maxItems"] == len(ids)
            result = {"support": [ids if len(ids) == 2 else []]}
        else:
            assert name == "Reflection"
            allowed = {
                status
                for branch in schema["schema"]["anyOf"]
                for status in branch["properties"]["status"]["enum"]
            }
            if len(data["observations"]) == 1:
                assert data["can_replan"] and allowed == {"REPLAN", "INSUFFICIENT", "CONFLICT"}
                result = {"status": "REPLAN", "missing_goal": 1, "source": "E1"}
            else:
                assert not data["can_replan"] and allowed == {
                    "EVIDENCE",
                    "INSUFFICIENT",
                    "CONFLICT",
                }
                result = {
                    "status": "EVIDENCE",
                    "items": [{"id": i, "kind": "QUOTE"} for i in data["support"][0]],
                }
        response = {"choices": [{"message": {"content": json.dumps(result)}}]}
        return httpx.Response(200, request=request, json=response)

    for key in ("ENABLE_INFERENCE", "AGENT_VERSION", "SGLANG_BASE_URL", "MODEL_NAME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AGENT_VERSION", "v2")
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr("backend.main.Model", CountedModel)
    with TestClient(create_app(tmp_path, samples=False)) as client:
        report = evaluate(client, client.app.state.model)
    assert report["passed"], report
    assert report["model"] == "fixture"
    assert report["agent_version"] == "v2"
    assert report["prompt_versions"].keys() == {"workflow", "extract"}
    assert report["model_calls"].keys() == {"understand", "plan", "analyze", "reflect", "extract"}
    for pair in report["pairs"]:
        for entry in ("direct", "selected"):
            row = pair[entry]
            assert row["calls"]["understand"] == 1
            assert row["stages"].count("replan") == 1
            assert row["stages"][0] == "check_scope" and row["stages"][-1] == "verify"
