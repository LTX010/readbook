"""Scripted HTTP replies test the model path without contacting a server."""

import asyncio
import json
from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.llm.external import ExternalModel
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store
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
            actions = ["search", "person", "relations", "memory", "first", "previous"]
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
                assert data["can_replan"] and allowed == {
                    "REPLAN",
                    "REVISE_PLAN",
                    "INSUFFICIENT",
                    "CONFLICT",
                }
                result = {
                    "status": "REPLAN",
                    "gap": "missing_link",
                    "need": "核实接收者的后续动作",
                    "missing_goal": 1,
                    "source": "E1",
                }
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


@pytest.mark.parametrize("external", [False, True], ids=["sglang", "external"])
def test_model_planning_contract_is_shared_on_the_wire(tmp_path, monkeypatch, external):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")
    text = "宋山来到城外。\n第二章 渡口\n赵青把铜铃递给宋山。"
    hidden = "未读的信物是玉佩。"
    question = "赵青把铜铃托付给谁，那个人头一回亮相是在什么地方？"
    position = {"goal": 2, "tool": "first", "target": "source"}
    tools = ["search", "person", "relations", "memory", "first", "previous"]
    requests = []

    async def respond(transport, request):
        body = json.loads(request.content)
        system, user = body["messages"]
        data = json.loads(user["content"])
        assert hidden not in str(body)
        if external:
            assert body["response_format"] == {"type": "json_object"}
            prompt, definition = system["content"].rsplit("\n", 1)
            schema = json.loads(definition)
        else:
            assert body["response_format"]["type"] == "json_schema"
            schema = body["response_format"]["json_schema"]["schema"]
            prompt = system["content"]
        index = len(requests)
        requests.append(data)
        if index == 0:
            assert "positions" in schema["properties"]
            assert data["anchor"] == "" and list(data["capabilities"]) == tools
            assert "evidence" not in data and "只需一个查找目标" not in prompt
            result = {
                "intent": "chain",
                "anchor": "赵青",
                "goals": ["接手人", "查接手者的地点"],
                "positions": [position],
            }
        elif index in (1, 2):
            assert "优先用" not in prompt and "memory_capability" not in data
            assert data["positions"] == [position]
            assert data["root_tools"] == tools
            assert data["source_tools"] == (tools if index == 2 else [])
            assert data["allowed_sources"] == (["E1"] if index == 2 else [])
            by_source = {}
            for branch in schema["anyOf"]:
                fields = branch["properties"]
                for key in fields.get("source", {}).get("enum", [""]):
                    by_source.setdefault(key, set()).update(fields["tool"]["enum"])
            assert by_source.pop("") == set(tools + ["finish"])
            assert by_source == ({"E1": set(tools)} if index == 2 else {})
            if index == 1:
                result = {"tool": "search", "query_terms": ["递给"]}
            else:
                assert data["observations"][0]["new_ids"] == ["E1"]
                result = {"tool": "first", "source": "E1", "term": "宋山"}
        elif index == 3:
            assert data["origins"]["E2"] == [["E1"]]
            result = {"support": [["E1"], ["E2"]]}
        else:
            assert data["can_select"]
            result = {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)

    async def ask(store, key):
        model = (
            ExternalModel(base_url="https://mock.example.test/v1", api_key="fixture", model="test")
            if external
            else Model()
        )
        model.ready = True
        try:
            return await ReadingAgent(store, model).run(key, 1, None, question)
        finally:
            await model.close()

    store = Store(tmp_path, "rules")
    with closing(store.db):
        key = store.add("story.txt", (text + "\n" + hidden).encode())["id"]
        store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        answer = asyncio.run(ask(store, key))
    assert len(requests) == 5 and answer["engine"] == "model" and not answer["fallback"]
    assert [i["text"] for i in answer["items"]] == text.splitlines()[::2]
    assert "positions" not in answer and "capabilities" not in answer
