"""Scripted HTTP replies test the model path without contacting a server."""

import json

import httpx
from fastapi.testclient import TestClient

from backend.main import create_app
from scripts.eval_agent import CountedModel, evaluate


def test_default_workflow_uses_scoped_schemas_and_replans(tmp_path, monkeypatch):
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
                search, others = schema["schema"]["anyOf"]
                assert set(search["properties"]) == {"tool", "query_terms"}
                assert search["properties"]["tool"]["enum"] == ["search"]
                assert set(others["properties"]) == {"tool"}
                assert others["properties"]["tool"]["enum"] == [*actions[1:], "finish"]
                result = {"tool": "relations"}
            else:
                assert data["replan_source"] == "E1"
                root, search, follow = schema["schema"]["anyOf"]
                assert search["properties"]["source"]["enum"] == ["E1"]
                assert search["properties"]["tool"]["enum"] == ["search"]
                assert "query_terms" not in follow["properties"]
                assert root["properties"]["tool"]["enum"] == ["finish"]
                assert follow["required"] == ["tool", "source", "term"]
                assert follow["properties"]["tool"]["enum"] == actions[1:]
                assert follow["properties"]["source"]["enum"] == ["E1"]
                result = {"tool": "relations", "source": "E1", "term": "江岚"}
        elif name == "Analysis":
            ids = list(data["evidence"])
            assert fields["support"]["items"]["items"]["enum"] == ids
            assert fields["support"]["items"]["maxItems"] == len(ids)
            assert fields["alternatives"]["items"] == fields["support"]
            assert fields["context"]["items"]["enum"] == ids
            item = "雨伞" if "雨伞" in data["question"] else "车票"
            matches = [eid for eid in ids if item in data["evidence"][eid]]
            result = {"support": [matches if len(matches) == 2 else []]}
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
            elif not all(data["support"]):
                assert allowed == {"INSUFFICIENT", "CONFLICT"}
                result = {"status": "INSUFFICIENT"}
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

    for key in ("ENABLE_INFERENCE", "SGLANG_BASE_URL", "MODEL_NAME"):
        monkeypatch.delenv(key, raising=False)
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
