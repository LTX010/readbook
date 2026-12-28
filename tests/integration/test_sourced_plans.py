"""Exercise the real V2 adapter and decoder contract, with no inference service."""

import asyncio
import json
from contextlib import closing

import httpx
import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store


async def ask(store, book, question, selection, reply):
    def respond(request):
        body = json.loads(request.content)
        contract = body["response_format"]["json_schema"]
        data = json.loads(body["messages"][1]["content"])
        answer = reply(contract["name"], contract["schema"], data)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})

    model = Model()
    await model.close()
    model.ready = True
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), base_url="http://localhost/v1/"
    ) as model.client:
        return await ReadingAgent(store, model).run(
            book["id"], book["revision"], selection, question
        )


ROLES = ("温华的向导是陆松。", "陆松的助手是冬青。", "冬青把望远镜借给庄齐。")
FIELD = ("顾鹤把画册借给张泉。", "张泉救下田朵。", "田朵是书院的讲师。")
QUESTION = "顾鹤借画册的对象救下了谁，获救者在书院担任什么？"


@pytest.mark.parametrize("selection", [None, Span(0, 2)])
@pytest.mark.parametrize(
    "question,lines,goals,targets",
    [
        (QUESTION, FIELD, ["借阅者", "获救者", "职务"], ["张泉", "田朵"]),
        ("温华的向导的助手借给谁望远镜？", ROLES, ["向导", "助手", "借用者"], ["陆松", "冬青"]),
    ],
)
def test_search_hops_and_explicit_group_choice_after_rewind(
    tmp_path, selection, question, lines, goals, targets
):
    def reply(stage, schema, data):
        calls.append(stage)
        if not full:
            assert lines[-1] not in str(data)
        if stage == "TaskPlan":
            bounds = schema["properties"]["goals"]
            assert bounds["minItems"] == len(goals)
            assert bounds["maxItems"] == 3
            return {"anchor": data["anchor"], "intent": "search", "goals": goals}
        if stage == "ToolAction":
            if not data["observations"]:
                assert "search" in schema["properties"]["tool"]["enum"]
                return {"tool": "search"}
            root, *hops = schema["anyOf"]
            assert root["properties"]["tool"]["enum"] == ["finish"]
            for branch in hops:
                fields = branch["properties"]
                (source,) = fields["source"]["enum"]
                assert source in data["observations"][-1]["ids"]
                assert all(term in data["evidence"][source] for term in fields["term"]["enum"])
            term = targets[len(data["observations"]) - 1]
            (eid,) = [i for i, words in data["followup_terms"].items() if term in words]
            assert any(
                h["properties"]["source"]["enum"] == [eid]
                and term in h["properties"]["term"]["enum"]
                for h in hops
            )
            return {"tool": "search", "source": eid, "term": term}
        assert full
        if stage == "Analysis":
            (required,) = data["joint_candidates"]
            assert [data["evidence"][i] for i in required] == list(lines)
            assert schema["properties"]["support"]["items"]["items"]["enum"] == required
            return {"support": [[i] for i in required]}
        assert stage == "Reflection"
        (group,) = schema["$defs"]["Choice"]["properties"]["id"]["enum"]
        assert data["joint_candidates"][group] == [ids[0] for ids in data["support"]]
        return {"status": "EVIDENCE", "items": [{"id": group, "kind": "QUOTE"}]}

    text = "\n第二章 途中\n".join(lines)
    store = Store(tmp_path, "test")
    with closing(store.db):
        book = store.add("行程.txt", text.encode())
        for full, cursor in [(True, len(text)), (False, text.index(lines[-1]))]:
            book = store.progress(
                book["id"], Change(revision=book["revision"], cursor=cursor, confirm=True)
            )
            calls = []
            result = asyncio.run(ask(store, book, question, selection, reply))
            expected = ["TaskPlan", "ToolAction", "ToolAction", "ToolAction"]
            assert calls == expected + (["Analysis", "Reflection"] if full else [])
            assert result["engine"] == "model" and result["fallback"] is None
            assert result["status"] == ("EVIDENCE" if full else "INSUFFICIENT")
            assert ("select" in result["tools"]) == full
            assert [i["text"] for i in result["items"]] == (list(lines) if full else [])


@pytest.mark.parametrize("fault", ["missing_source", "invented_source", "wrong_quote", "replan"])
def test_invalid_target_never_executes_even_if_transport_ignores_schema(tmp_path, fault):
    calls = []

    def reply(stage, schema, data):
        calls.append(stage)
        if stage == "TaskPlan":
            return {"anchor": data["anchor"], "intent": "chain", "goals": ["接手者", "藏处"]}
        assert stage == "ToolAction"
        if not data["observations"]:
            return {"tool": "search"}
        source = next(i for i, q in data["evidence"].items() if "卫谦" in q)
        if fault == "replan":
            if not data["replan_source"]:
                return {"tool": "search", "source": source, "term": "卫谦"}
            assert data["replan_source"] == source and data["tools"] == ["search"]
            return {"tool": "search", "source": source, "term": "卫谦的藏处"}
        if fault == "wrong_quote":
            assert any("杜鸿" in q for q in data["evidence"].values())
            return {"tool": "search", "source": source, "term": "杜鸿"}
        return {
            "tool": "search",
            "source": "" if fault == "missing_source" else "E9",
            "term": "卫谦",
        }

    text = "夏云把星图递给卫谦。" if fault == "replan" else "夏云把星图递给卫谦。\n杜鸿帮助夏云。"
    store = Store(tmp_path, "test")
    with closing(store.db):
        key = store.add("星图.txt", text.encode())["id"]
        book = store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        result = asyncio.run(
            ask(store, book, "夏云把星图递给了谁，接手者把它藏在哪里？", None, reply)
        )
    assert calls == ["TaskPlan"] + ["ToolAction"] * (3 if fault == "replan" else 2)
    assert result["engine"] == "rules" and result["fallback"] == "invalid_action"
    assert result["status"] == "INSUFFICIENT" and result["items"] == []


@pytest.mark.parametrize(
    "outcome", ["finish", "denied", "missing_support", "CONFLICT", "INSUFFICIENT"]
)
def test_group_is_not_an_automatic_answer(tmp_path, outcome):
    calls = []

    def reply(stage, schema, data):
        calls.append(stage)
        if stage == "TaskPlan":
            return {
                "anchor": data["anchor"],
                "intent": "chain",
                "goals": ["借阅者", "获救者", "职务"],
            }
        if stage == "ToolAction":
            if not data["observations"]:
                return {"tool": "search"}
            if outcome == "finish":
                return {"tool": "finish"}
            target = ["张泉", "田朵"][data["goal"] - 2]
            source = next(
                i for i in data["observations"][-1]["ids"] if target in data["evidence"][i]
            )
            return {"tool": "search", "source": source, "term": target}
        if stage == "Analysis":
            support = [[i] for i in data["joint_candidates"][0]]
            if outcome == "missing_support":
                support[-1] = []
            return {"support": support}
        assert stage == "Reflection"
        allowed = {s for b in schema["anyOf"] for s in b["properties"]["status"]["enum"]}
        assert {"CONFLICT", "INSUFFICIENT"} <= allowed
        if outcome == "missing_support":
            assert "EVIDENCE" not in allowed
            # Even an off-contract model choice cannot supply a missing goal.
            return {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}
        return {"status": outcome}

    text = "\n第二章 途中\n".join(FIELD)
    if outcome == "denied":
        text += "\n田朵不是书院的讲师。"
    store = Store(tmp_path, "test")
    with closing(store.db):
        key = store.add("书院.txt", text.encode())["id"]
        book = store.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        result = asyncio.run(ask(store, book, QUESTION, None, reply))
    assert ("Reflection" in calls) == (outcome not in {"finish", "denied"})
    assert result["engine"] == "model" and result["fallback"] is None
    assert result["status"] == "INSUFFICIENT" and result["items"] == []


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "question,lines,targets,anchor",
    [
        (
            "林岸把航图封进几号木箱，后来这个木箱被送到哪里？",
            ["林岸把航图封进十七号木箱。", "十七号木箱被送到了海事馆。"],
            ["十七号木箱"],
            "林岸",
        ),
        (
            "接过周杉手册的人把它放在哪里？",
            ["手册由周杉交给梁予。", "梁予把手册放进了储物柜。"],
            ["梁予"],
            "周杉",
        ),
        (
            "齐星把灯笼交给谁，对方以什么化名发表诗集？",
            ["齐星把灯笼交给靳池。", "靳池的化名是苍羽。", "苍羽发表了诗集。"],
            ["靳池", "苍羽"],
            "齐星",
        ),
        (
            "程羽的老师从背包里发现了什么，徽章正面还有什么？",
            ["程羽的老师是白梨。", "白梨从背包里发现了一枚徽章。", "徽章正面还刻着白鹤。"],
            ["白梨", "徽章"],
            "程羽",
        ),
    ],
)
def test_shortest_plan_and_first_legal_search_keep_source_across_chapters(
    tmp_path, selected, question, lines, targets, anchor
):
    """A decoder choosing the first search must not repeat the root when a clue exists."""

    def reply(stage, schema, data):
        if not full:
            assert lines[-1] not in str(data)
        if stage == "TaskPlan":
            bounds = schema["properties"]["goals"]
            goals = [f"目标{i}" for i in range(bounds["minItems"])]
            if "几号" in question:
                assert bounds["maxItems"] == 2
            return {"anchor": data["anchor"], "intent": "search", "goals": goals}
        if stage == "ToolAction":
            if not data["observations"]:
                return {"tool": "search"}
            root, *hops = schema["anyOf"]
            if "search" in root["properties"]["tool"]["enum"]:
                return {"tool": "search"}
            assert root["properties"]["tool"]["enum"] == ["finish"]
            if data.get("review"):
                return {"tool": "finish"}
            fields = next(
                h["properties"] for h in hops if "search" in h["properties"]["tool"]["enum"]
            )
            (eid,) = fields["source"]["enum"]
            (term,) = fields["term"]["enum"]
            assert eid in data["observations"][-1]["ids"] and term in data["evidence"][eid]
            trail.append(term)
            return {"tool": "search", "source": eid, "term": term}
        if stage == "Analysis":
            ids = schema["properties"]["support"]["items"]["items"]["enum"]
            return {"support": [ids for _ in data["goals"]]}
        assert stage == "Reflection"
        if len(data["evidence"]) < len(data["goals"]):
            return {"status": "INSUFFICIENT"}
        ids = list(data.get("joint_candidates", {})) or list(data["evidence"])
        return {"status": "EVIDENCE", "items": [{"id": i, "kind": "QUOTE"} for i in ids]}

    text = "\n第二章 途中\n".join(lines)
    start = text.index(anchor)
    selection = Span(start, start + len(anchor)) if selected else None
    store = Store(tmp_path, "test")
    with closing(store.db):
        book = store.add("途中.txt", text.encode())
        for full, cursor in [(True, len(text)), (False, text.index(lines[-1]))]:
            book = store.progress(
                book["id"], Change(revision=book["revision"], cursor=cursor, confirm=True)
            )
            trail = []
            result = asyncio.run(ask(store, book, question, selection, reply))
            assert trail == targets
            assert result["engine"] == "model" and result["fallback"] is None
            assert len(result["steps"]) == len(lines)
            assert result["status"] == ("EVIDENCE" if full else "INSUFFICIENT")
            assert [item["text"] for item in result["items"]] == (lines if full else [])
            if full:
                assert result["tools"].count("select") == 1
