"""Real lookups and proof checks, with only the model's replies controlled."""

import asyncio
import json
from contextlib import closing
from copy import deepcopy

import httpx
import pytest

from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.reading_agent.llm.external import ExternalModel
from backend.reading_agent.llm.schemas import TaskPlan, output_schema, reflection_schema
from backend.storage import Store
from backend.text import Problem
from scripts.evidence_diagnostics import capture, corrections
from scripts.release_matrix import check_corrections
from scripts.scope_replay import CheckedModel
from tests.agent.workflow import WorkflowStub

EARLY = "贺秋正在后台校准挂钟。"
OPEN = "贺秋用铜钥匙打开了侧门。"
TEXT = EARLY + "\n第二章 门后\n" + OPEN
Q = "贺秋用什么打开了侧门？"
START = {"intent": "first", "anchor": "贺秋", "goals": ["核对首次出现"]}
FIX = {"intent": "search", "anchor": "贺秋", "goals": ["核对开门工具"]}
REVISE = {
    "status": "REVISE_PLAN",
    "missing_goal": 1,
    "gap": "wrong_target",
    "need": "应查开门工具而非首次出现",
}
SELECT = {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}
FIND = {"tool": "search", "query_terms": ["侧门"]}
STOP = {"tool": "finish"}


class Reader(WorkflowStub):
    def __init__(
        self,
        *,
        plan=START,
        revision=FIX,
        actions=(FIND,),
        decisions=(REVISE, SELECT),
        analyses=None,
    ):
        self.plans = iter([plan, revision])
        self.actions = iter(actions)
        self.decisions = iter(decisions)
        self.analyses = iter(analyses) if analyses else None
        self.inputs = []
        self.lookups = []
        self.pools = []
        self.reviews = []

    async def understand(self, data):
        self.inputs.append(deepcopy(data))
        value = next(self.plans)
        return value(data) if callable(value) else value

    async def act(self, data):
        self.lookups.append(deepcopy(data))
        return next(self.actions)

    async def analyze(self, data):
        self.pools.append(deepcopy(data))
        if self.analyses:
            return next(self.analyses)
        eid = next(k for k, v in data["evidence"].items() if v == OPEN)
        return {"support": [[eid] for _ in data["goals"]]}

    async def reflect(self, data):
        self.reviews.append(deepcopy(data))
        return next(self.decisions)


@pytest.fixture
def db(tmp_path, monkeypatch):
    for switch in ("ENABLE_PLAN_REVISION", "ENABLE_REPLAN_FEEDBACK", "ENABLE_REVIEW_SEARCH"):
        monkeypatch.setenv(switch, "1")
    store = Store(tmp_path, "rules")
    with closing(store.db):
        yield store


def ask(db, model, *, text=TEXT, question=Q, selected=False, suffix="未读内容"):
    key = db.add("story.txt", (text + "\n" + suffix).encode())["id"]
    db.progress(key, Change(revision=0, cursor=len(text), confirm=True))
    selection = Span(0, 2) if selected else None
    with capture() as trace:
        result = asyncio.run(ReadingAgent(db, model).run(key, 1, selection, question))
    trace.finish(result)
    assert result["engine"] == "model" and not result["fallback"]
    assert suffix not in str((model.inputs, model.lookups, model.pools, model.reviews, result))
    assert REVISE["need"] not in str((result, trace.attempts))
    return result, trace.attempts[0]


def statuses(data):
    return {v for b in reflection_schema(data)["anyOf"] for v in b["properties"]["status"]["enum"]}


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize("origin", ["intent", "position"])
def test_reflection_can_request_a_fresh_plan_on_the_same_pool(db, selected, origin):
    plan = (
        START
        if origin == "intent"
        else {**FIX, "positions": [{"goal": 1, "tool": "first", "target": "anchor"}]}
    )
    m = Reader(plan=plan)
    out, attempt = ask(db, m, selected=selected)
    assert [i["text"] for i in out["items"]] == [OPEN]
    assert out["intent"] == "search" and len(out["steps"]) == 1
    assert len(m.inputs) == len(m.reviews) == len(m.pools) == 2
    first, final = m.reviews
    assert "REVISE_PLAN" in statuses(first) and "EVIDENCE" not in statuses(first)
    assert statuses(final) == {"EVIDENCE", "INSUFFICIENT", "CONFLICT"}
    issue = first["verification_issues"][0]
    assert (issue["code"], issue["goal"], issue["tool"], issue["target"]) == (
        "position_mismatch",
        1,
        "first",
        "anchor",
    )
    correction = m.inputs[1]
    assert correction["verification_issues"] == [issue]
    assert correction["previous_plan"]["intent"] == plan["intent"]
    assert correction["review_gap"]["need"] == REVISE["need"]
    assert correction["anchor"] == "贺秋"
    assert output_schema(TaskPlan, correction)["properties"]["anchor"]["enum"] == ["贺秋"]
    assert first["evidence"] == correction["evidence"] == final["evidence"]
    assert first["observations"] == final["observations"]
    assert not final.get("verification_issues") and final["goals"] == FIX["goals"]
    assert [c["correction"] for c in attempt["calls"] if c["correction"]] == ["revise_plan"]
    check_corrections(attempt, {"plan_revision": True, "replan_feedback": True})


@pytest.mark.parametrize("goal", [1, 2])
def test_repeated_id_can_certify_a_position_for_the_requested_goal_only(db, goal):
    early = "沈砚第一次进山，是来给水文站修一把尺子的。"
    give = "许岸把钥匙交给沈砚。"
    text = early + "\n第二章 渡口\n" + give
    m = Reader(
        plan={
            "intent": "chain",
            "anchor": "许岸",
            "goals": ["查接手者", "查首次出现"],
            "positions": [{"goal": 2, "tool": "first", "target": "source"}],
        },
        actions=(
            {"tool": "search", "query_terms": ["钥匙", "进山"]},
            STOP,
            {"tool": "first", "source": "E1", "term": "沈砚"},
        ),
        analyses=[{"support": [["E1"], ["E2"]]}] * 2,
        decisions=(
            {
                **REVISE,
                "status": "REPLAN",
                "gap": "position_mismatch",
                "source": "E1",
                "need": "查接手者首次出现",
                "missing_goal": goal,
            },
            SELECT,
        ),
    )
    result, a = ask(db, m, text=text, question="许岸把钥匙交给谁，对方第一次出现时进山做什么？")
    assert a["steps"][-1]["ids"] == ["E2"] and a["steps"][-1]["new_count"] == 0
    if goal == 2:
        assert [i["text"] for i in result["items"]] == [early, give]
        assert len(m.reviews) == 2 and not m.reviews[1]["can_revise_plan"]
        assert any(v["reason"] == "new_proof" for v in a["reviews"])
        row = {
            "attempts": [a],
            "required_spans": a["steps"][0]["spans"][:2],
            "issues": [],
            "reasons": [],
            "outcome": "passed",
        }
        stats = corrections([row], "replan")
        assert stats["new_proof"] == 1 and stats["new_evidence"] == 0
    else:
        assert not result["items"] and len(m.reviews) == 1
    assert m.lookups[-1]["verification_issues"][0]["goal"] == 2
    assert m.lookups[-1]["allowed_sources"] == ("E1",)


@pytest.mark.parametrize("switch", ["ENABLE_PLAN_REVISION", "ENABLE_REPLAN_FEEDBACK"])
def test_revision_switch_removes_only_the_plan_branch(db, monkeypatch, switch):
    monkeypatch.setenv(switch, "0")
    m = Reader()
    result, _ = ask(db, m)
    assert not result["items"] and len(m.inputs) == 1
    assert statuses(m.reviews[0]) == {"REPLAN", "INSUFFICIENT", "CONFLICT"}
    assert ("verification_issues" in m.reviews[0]) == (switch == "ENABLE_PLAN_REVISION")


@pytest.mark.parametrize(
    "override",
    [
        {"missing_goal": 2},
        {"source": "E1"},
        {"items": SELECT["items"]},
        {"need": " "},
        {"gap": "ignore_limits"},
        {"intent": "search"},
    ],
)
def test_bad_revision_request_is_not_a_plan_or_a_lookup(db, override):
    m = Reader(decisions=[{**REVISE, **override}])
    result, _ = ask(db, m)
    assert not result["items"] and len(m.inputs) == len(m.lookups) == 1


@pytest.mark.parametrize(
    "revision",
    [
        START,
        {**FIX, "anchor": "侧门"},
        {**FIX, "anchor": "后文"},
        {**FIX, "goals": []},
        {**FIX, "source": "E1"},
        {**FIX, "positions": [{"goal": 2, "tool": "first", "target": "anchor"}]},
    ],
)
def test_invalid_or_unchanged_plan_stops_without_more_model_calls(db, revision):
    m = Reader(revision=revision)
    result, a = ask(db, m, selected=True)
    assert not result["items"] and len(m.inputs) == 2
    assert len(m.pools) == len(m.lookups) == len(m.reviews) == 1
    if revision == START:
        assert a["reviews"][-1]["reason"] == "unchanged_plan"


@pytest.mark.parametrize(
    "question",
    [
        "贺秋第一次出现在哪里？",
        "贺秋头一回亮相是在什么地方？",
        "贺秋上次提到时在哪？",
        "贺秋用什么开门，对方首次出现在哪？",
    ],
)
def test_revision_cannot_dismiss_a_readers_position_request(db, question):
    position = "previous" if "上次" in question else "first"
    plan = {**START, "intent": position}
    if "对方" in question:
        plan = {**FIX, "positions": [{"goal": 1, "tool": "first", "target": "source"}]}
    m = Reader(plan=plan)
    result, _ = ask(db, m, question=question)
    assert not result["items"] and len(m.pools) == 1


def test_ordinal_event_can_be_distinguished_from_first_mention(db):
    m = Reader()
    result, _ = ask(db, m, question="贺秋第一次开侧门用的是什么？")
    assert [v["text"] for v in result["items"]] == [OPEN]


def test_revision_neither_requires_nor_grants_another_lookup(db, monkeypatch):
    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "0")
    m = Reader()
    result, _ = ask(db, m)
    assert not m.reviews[0]["can_replan"]
    assert statuses(m.reviews[0]) == {"REVISE_PLAN", "INSUFFICIENT", "CONFLICT"}
    assert result["items"] and len(m.lookups) == 1


@pytest.mark.parametrize(
    "later",
    [
        REVISE,
        {**REVISE, "status": "REPLAN"},
        {"status": "INSUFFICIENT"},
        {"status": "EVIDENCE", "items": [{"id": "E9", "kind": "QUOTE"}]},
    ],
)
def test_one_shared_correction_and_no_automatic_selection(db, later):
    m = Reader(decisions=[REVISE, later])
    result, _ = ask(db, m)
    assert len(m.inputs) == len(m.pools) == len(m.reviews) == 2 and len(m.lookups) == 1
    assert not result["items"] and not m.reviews[-1]["can_replan"]
    assert "REVISE_PLAN" not in statuses(m.reviews[-1])


def test_valid_group_cannot_be_replaced_by_an_unsolicited_revision(db):
    m = Reader(plan=FIX)
    result, _ = ask(db, m)
    assert not result["items"] and len(m.inputs) == 1
    assert "REVISE_PLAN" not in statuses(m.reviews[0])


def test_revision_can_change_goal_count_but_never_add_candidates(db):
    m = Reader(
        plan={**FIX, "goals": ["开门", "不存在的子问"]},
        actions=[FIND, STOP],
        analyses=[{"support": [["E1"], []]}, {"support": [["E1"]]}],
        decisions=[{**REVISE, "missing_goal": 2}, SELECT],
    )
    result, _ = ask(db, m, text=OPEN)
    assert result["items"][0]["text"] == OPEN
    assert m.reviews[0]["verification_issues"][0]["goal"] == 2
    assert len(m.reviews[1]["support"]) == 1
    assert len(m.lookups) == 2 and len(result["steps"]) == 1


def test_scope_is_rechecked_after_waiting_for_a_new_plan(db, monkeypatch):
    add = db.add

    def bind(*args, **kwargs):
        row = add(*args, **kwargs)

        def stale(data):
            db.progress(row["id"], Change(revision=1, cursor=0, confirm=True))
            return FIX

        m.plans = iter([START, stale])
        return row

    monkeypatch.setattr(db, "add", bind)
    m = Reader()
    with pytest.raises(Problem) as exc:
        ask(db, m)
    assert exc.value.code == "SCOPE_CHANGED"
    assert len(m.pools) == len(m.reviews) == 1


@pytest.mark.parametrize("external", [False, True], ids=["sglang", "external"])
def test_revision_on_wire_is_bounded_private_and_prefix_only(db, monkeypatch, external):
    payloads = []
    replies = [START, FIND, {"support": [["E1"]]}, REVISE, FIX, {"support": [["E1"]]}, SELECT]

    async def respond(transport, request):
        body = json.loads(request.content)
        system, user = body["messages"]
        payload = json.loads(user["content"])
        assert "未读" not in user["content"]
        if external:
            prompt, raw = system["content"].rsplit("\n", 1)
            schema = json.loads(raw)
        else:
            prompt = system["content"]
            schema = body["response_format"]["json_schema"]["schema"]
        i = len(payloads)
        payloads.append(payload)
        if i == 3:
            assert "REVISE_PLAN" in prompt and "REVISE_PLAN" in statuses(payload)
            assert payload["verification_issues"][0]["code"] == "position_mismatch"
        if i == 4:
            assert "previous_plan" in prompt
            assert schema["properties"]["anchor"]["enum"] == [START["anchor"]]
            assert payload["evidence"] == payloads[2]["evidence"]
        if i == 6:
            assert not payload["can_revise_plan"] and not payload["can_replan"]
            assert "REVISE_PLAN" not in str(schema)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(replies[i])}}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)

    async def exercise():
        def create(suffix):
            key = db.add("book.txt", (OPEN + "\n" + suffix).encode())["id"]
            db.progress(key, Change(revision=0, cursor=len(OPEN), confirm=True))
            return key

        model = (
            ExternalModel(base_url="https://fixture.example.test/v1", api_key="test", model="test")
            if external
            else CheckedModel()
        )
        model.ready = True
        try:
            key = create("未读终章")
            agent = ReadingAgent(db, model)
            with capture() as trace:
                result = await agent.run(key, 1, None, Q)
            trace.finish(result)
            assert [v["text"] for v in result["items"]] == [OPEN]
            assert REVISE["need"] not in str((result, trace.attempts))
            row = {
                "attempts": trace.attempts,
                "required_spans": [[0, len(OPEN)]],
                "outcome": "passed",
                "issues": [],
                "reasons": [],
            }
            stats = corrections([row], "revise_plan")
            assert stats["revised"] == 1
            assert stats["triggered"] == stats["reflected_after"] == stats["answerable_passed"] == 1
            if not external:
                await model.compare(agent, create("未读替换"), 1, None, Q, result, "revision")
                assert model.summary()["verified"] == 1
        finally:
            await model.close()

    asyncio.run(exercise())
    assert len(payloads) == 7
