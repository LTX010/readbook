"""Cross-chapter follow-ups must resolve to exact visible objects and complete groups."""

import asyncio
from contextlib import closing

import pytest

from backend.agent import ReadingAgent, Span
from backend.reading_agent.llm.schemas import action_schema
from backend.storage import Store
from scripts.eval_semantic import advance

FIRST = "孟晴把玉扣锁进十二号柜子。"
NEXT = "后来，十二号柜子被运到西门仓库。"
QUESTION = "孟晴把玉扣锁进几号柜子，后来这个柜子被运到了哪里？"


@pytest.mark.parametrize("sel", [None, Span(0, 2)])
@pytest.mark.parametrize(
    "next_line,valid",
    [
        (NEXT, True),
        ("后来，二号柜子被运到西门仓库。", False),
        ("听说十二号柜子被运到西门仓库。", False),
        (NEXT + "\n十二号柜子被运到南门码头。", False),
    ],
)
def test_numbered_object_keeps_its_identity(tmp_path, sel, next_line, valid):
    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = FIRST + "\n第二章 搬运\n" + next_line
        key = store.add("货物.txt", text.encode())["id"]
        for cursor in (len(text), len(FIRST)):
            rev = advance(store, key, cursor)
            answer = asyncio.run(ReadingAgent(store, version="v2").run(key, rev, sel, QUESTION))
            assert [x["text"] for x in answer["items"]] == (
                [FIRST, NEXT] if valid and cursor == len(text) else []
            )


def test_decoder_cannot_append_a_goal_to_the_person():
    schema = action_schema(
        {
            "tools": ["search", "person"],
            "replan_source": "E1",
            "anchor": "孟晴",
            "evidence": {"E1": "孟晴把信交给丁可。", "E2": "丁可跑到门外。"},
            "observations": [
                {"term": "孟晴", "links": [{"id": "E1", "subject": "孟晴", "object": "丁可"}]}
            ],
        }
    )
    root, follow = schema["anyOf"]
    assert root["properties"]["tool"]["enum"] == ["finish"]
    assert follow["properties"]["source"]["enum"] == ["E1"]
    assert follow["properties"]["term"]["enum"] == ["丁可"]


def test_duplicate_stops_search_but_still_requires_explicit_selection(tmp_path):
    class Planner:
        ready = True

        async def understand(self, data):
            return {"intent": "chain", "anchor": "孟晴", "goals": ["使用者", "编号", "去向"]}

        async def act(self, data):
            if data["goal"] == 1:
                return {"tool": "search"}
            return {"tool": "search", "source": "E1", "term": "十二号柜子"}

        async def analyze(self, data):
            return {"support": [["E1"], ["E1"], ["E2"]]}

        async def reflect(self, data):
            assert not data["can_replan"]
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}

    store = Store(tmp_path, "rules")
    with closing(store.db):
        text = FIRST + "\n第二章 搬运\n" + NEXT
        key = store.add("货物.txt", text.encode())["id"]
        rev = advance(store, key, len(text))
        answer = asyncio.run(
            ReadingAgent(store, Planner(), version="v2").run(key, rev, None, QUESTION)
        )
        assert answer["fallback"] is None and len(answer["steps"]) == 2
        assert answer["tools"].count("plan") == 3 and answer["tools"].count("select") == 1
        assert [i["text"] for i in answer["items"]] == [FIRST, NEXT]
