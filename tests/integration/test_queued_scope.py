"""No stale request may leave a busy model queue, even if its result would be ignored."""

import asyncio
import json

import httpx
import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.llm.external import ExternalModel
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store
from backend.text import Problem

BODY = "罗安是天文台的工程师。"


class WaitingSlot(asyncio.Semaphore):
    """Hold the target call at the real adapter's semaphore boundary."""

    def __init__(self, block_at):
        super().__init__(1)
        self.remaining = block_at
        self.waiting = asyncio.Event()

    async def acquire(self):
        self.remaining -= 1
        if self.remaining == 0:
            await super().acquire()
            self.waiting.set()
        return await super().acquire()


@pytest.mark.parametrize("provider", ["sglang", "external"])
@pytest.mark.parametrize(
    "stage,block_at",
    [("understand", 1), ("act", 2), ("analyze", 3), ("reflect", 4), ("replan", 5)],
)
@pytest.mark.parametrize("change", ["rollback", "delete"])
def test_progress_change_in_queue(tmp_path, monkeypatch, provider, stage, block_at, change):
    monkeypatch.delenv("SGLANG_BASE_URL", raising=False)
    store = Store(tmp_path, "rules")
    key = store.add("test.txt", BODY.encode())["id"]
    store.progress(key, Change(revision=0, cursor=len(BODY), confirm=True))
    sent = []

    def respond(request):
        sent.append(request)
        action = [
            {"intent": "search", "goals": ["职业"]},
            {"tool": "search"},
            {"support": [[]]},
            {
                "status": "REPLAN",
                "gap": "missing_link",
                "need": "核实职业",
                "missing_goal": 1,
                "source": "E1",
            },
        ][len(sent) - 1]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(action)}}]})

    async def run():
        model = (
            Model()
            if provider != "external"
            else ExternalModel(base_url="https://example.org/v1", api_key="test", model="mock")
        )
        await model.client.aclose()
        model.ready = True
        model.client = httpx.AsyncClient(
            transport=httpx.MockTransport(respond), base_url="http://localhost/v1/"
        )
        model.slots = WaitingSlot(block_at)
        agent = ReadingAgent(store, model)
        task = asyncio.create_task(agent.run(key, 1, Span(0, 2), "罗安的职业是什么？"))
        try:
            await asyncio.wait_for(model.slots.waiting.wait(), timeout=2)
            if change == "rollback":
                store.progress(key, Change(revision=1, cursor=0, confirm=True))
            else:
                store.delete(key)
            model.slots.release()
            with pytest.raises(Problem) as error:
                await asyncio.wait_for(task, timeout=2)
            assert error.value.code == (
                "SCOPE_CHANGED" if change == "rollback" else "BOOK_NOT_FOUND"
            )
            assert len(sent) == block_at - 1, stage
            assert not model.slots.locked()
            if provider != "external":
                assert model.front == 0
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await model.close()

    try:
        asyncio.run(run())
    finally:
        store.db.close()
