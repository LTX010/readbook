"""Replaying a real typed decision must never send the altered book to the provider."""

import asyncio
import json
from contextlib import closing

import httpx
import pytest

from backend.agent import ReadingAgent
from backend.reading_agent.contracts import Span
from backend.storage import Store
from scripts.eval_semantic import advance
from scripts.scope_replay import CheckedModel


@pytest.mark.parametrize("changed", [False, True])
def test_compare_ordered_model_inputs_without_second_inference(tmp_path, changed):
    story = "月明把书交给秋生。"
    question = "月明把书交给谁？"
    requests = []

    async def run():
        model = CheckedModel()
        await model.client.aclose()

        def mock(request):
            requests.append(request)
            data = json.loads(request.content)
            assert "后文" not in data["messages"][1]["content"]
            step = data["response_format"]["json_schema"]["name"]
            if step == "ToolAction":
                branches = data["response_format"]["json_schema"]["schema"]["anyOf"]
                assert any("query_terms" in b["properties"] for b in branches)
            if step in {"Analysis", "Reflection"}:
                item = json.loads(data["messages"][1]["content"])["observations"][0]
                assert item["rewritten"] and item["new_ids"] == ["E1"]
                assert "改写线索" not in str(data["messages"][1])
            answer = {
                "TaskPlan": {"intent": "search", "anchor": "月明", "goals": ["接收者"]},
                "ToolAction": {"tool": "search", "query_terms": ["送到", "改写线索"]},
                "Analysis": {"support": [["E1"]]},
                "Reflection": {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]},
            }[step]
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(answer)}}]}
            )

        model.client = httpx.AsyncClient(
            base_url="http://127.0.0.1/v1/", transport=httpx.MockTransport(mock)
        )
        model.ready = True
        store = Store(tmp_path, "test")
        try:
            with closing(store.db):
                key = store.add("a.txt", (story + "后文甲。").encode())["id"]
                rev = advance(store, key, len(story))
                agent = ReadingAgent(store, model)
                result = await agent.run(key, rev, Span(0, 2), question)
                assert result["status"] == "EVIDENCE" and len(requests) == 4
                text = story.replace("秋生", "李四") if changed else story
                other = store.add("b.txt", (text + "后文乙。").encode())["id"]
                new = advance(store, other, len(text))
                await model.compare(agent, other, new, Span(0, 2), question, result, "pair")
                assert len(requests) == 4 and not model.frames and not model.playback
                assert model.mismatches == (["pair"] if changed else [])
                assert model.checked == int(not changed)
                assert "月明" not in str(model.summary())
        finally:
            await model.close()

    asyncio.run(run())
