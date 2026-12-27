"""Scripted HTTP replies test the model path without contacting a server."""

import json

import httpx
from fastapi.testclient import TestClient

from backend.main import create_app
from scripts.eval_agent import CountedModel, evaluate


def test_model_pairs_with_scripted_provider(tmp_path, monkeypatch):
    async def send(self, request, **kwargs):
        assert request.url.host == "127.0.0.1"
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
    model = CountedModel()
    with TestClient(create_app(tmp_path, model=model, samples=False)) as client:
        report = evaluate(client, model)
    assert report["passed"], report
    assert report["model"] == "fixture"
    assert report["model_calls"].keys() == {"plan", "choose", "extract"}
    for entry in ("direct", "selected"):
        first, second = report["pairs"][1][entry]["steps"]
        assert second["source"] in first["ids"]
