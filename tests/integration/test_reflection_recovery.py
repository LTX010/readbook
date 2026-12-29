"""A correction must earn its own complete, in-scope selection without a second retry."""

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
from backend.reading_agent.llm.schemas import reflection_schema
from backend.storage import Store
from backend.text import Problem
from scripts.evidence_diagnostics import capture
from scripts.scope_replay import CheckedModel
from tests.agent.workflow import WorkflowStub

GIVE = "赵青把铜铃递给宋山。"
HIDE = "到了客栈，宋山把它收进木柜。"
TEXT = GIVE + "\n" + HIDE
Q = "赵青把铜铃交给谁，接手者后来把它藏在哪儿？"
SEARCH = {"tool": "search"}
FINISH = {"tool": "finish"}
FOLLOW = {"tool": "search", "source": "E1", "term": "宋山", "query_terms": ["收进"]}
DUP = {"support": [["E1", "E1"], ["E2"]]}
VALID = {"support": [["E1"], ["E2"]]}
MISSING = {"support": [["E1"], []]}
EVIDENCE = {"status": "EVIDENCE", "items": [{"id": "G1", "kind": "QUOTE"}]}
ABSTAIN = {"status": "INSUFFICIENT"}
REPLAN = {
    "status": "REPLAN",
    "missing_goal": 2,
    "source": "E1",
    "gap": "missing_link",
    "need": "核实接手者把铜铃放在哪里",
}


class Reader(WorkflowStub):
    allow_analysis_repair = True
    allow_reselection = True

    def __init__(self, analyses, decisions=(), actions=(SEARCH, FINISH), *, anchor="赵青"):
        super().__init__(intent="chain", steps=2, anchor=anchor)
        self.analyses = iter(analyses)
        self.decisions = iter(decisions)
        self.actions = iter(actions)
        self.plans = []
        self.inputs = []
        self.reviews = []

    async def act(self, data):
        self.plans.append(deepcopy(data))
        return next(self.actions)

    async def analyze(self, data):
        self.inputs.append(deepcopy(data))
        answer = next(self.analyses)
        if callable(answer):
            return answer(data)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def reflect(self, data):
        self.reviews.append(deepcopy(data))
        return next(self.decisions)


@pytest.fixture
def db(tmp_path, monkeypatch):
    for key in (
        "ENABLE_ANALYSIS_REPAIR",
        "ENABLE_REPLAN_FEEDBACK",
        "ENABLE_REVIEW_SEARCH",
        "ENABLE_LOCAL_RESELECTION",
    ):
        monkeypatch.setenv(key, "1")
    store = Store(tmp_path, "rules")
    with closing(store.db):
        yield store


def ask(db, reader, text=TEXT, question=Q, *, selected=False, cursor=None, enabled=True):
    key = db.add("story.txt", text.encode())["id"]
    db.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
    with capture(enabled) as trace:
        result = asyncio.run(
            ReadingAgent(db, reader).run(key, 1, Span(0, 2) if selected else None, question)
        )
    if trace:
        trace.finish(result)
    assert not result["fallback"] and result["engine"] == "model"
    assert "analysis_feedback" not in str(result) and "review_gap" not in str(result)
    return result, trace.attempts[0] if trace else None


@pytest.mark.parametrize("selected", [False, True])
@pytest.mark.parametrize(
    "bad,code",
    [(DUP, "duplicate_id"), ({**VALID, "alternatives": [VALID["support"]]}, "duplicate_group")],
)
def test_repair_uses_the_same_evidence_and_replaces_the_whole_declaration(db, selected, bad, code):
    model = Reader([bad, VALID], [EVIDENCE])
    result, attempt = ask(db, model, selected=selected)
    assert [i["text"] for i in result["items"]] == [GIVE, HIDE]
    assert [s["tool"] for s in result["steps"]] == ["search"]
    assert result["tools"].count("analyze") == 2
    first, second = model.inputs
    feedback = second.pop("analysis_feedback")
    assert first == second
    assert feedback == dict(
        stage="analyze",
        code=code,
        allowed_actions=["resubmit_analysis"],
        **({"goal": 1} if code == "duplicate_id" else {}),
    )
    assert model.reviews[0]["support"] == VALID["support"]
    assert not model.reviews[0]["can_replan"] and "analysis_feedback" not in model.reviews[0]
    assert [c["correction"] for c in attempt["calls"] if c.get("correction")] == ["analysis_repair"]
    assert any(v["reason"] == "resubmitted" for v in attempt["reviews"])
    assert Q not in str(attempt) and GIVE not in str(attempt)


@pytest.mark.parametrize(
    "bad,code",
    [
        ({"support": [["E1", "E1"], ["E9"]]}, "unknown_id"),
        ({**DUP, "alternatives": [[["E2"], ["E9"]]]}, "unknown_id"),
        ({**DUP, "context": ["G1"]}, "unknown_id"),
        ({**DUP, "alternatives": [[[], ["E2"]]]}, "incomplete_alternative"),
        ({**DUP, "context": ["E2"]}, "context_only"),
        ({**DUP, "alternatives": [[["E2"], ["E1"]]]}, "ambiguous_group"),
        ({"support": [["E1", "E1"]]}, "goal_count"),
    ],
)
def test_nonrepairable_error_takes_priority_over_duplicate(db, bad, code):
    model = Reader([bad])
    result, attempt = ask(db, model)
    assert not result["items"] and not model.reviews
    assert len(model.inputs) == 1 and attempt["failure"] == "invalid_selection"
    assert any(v["reason"] == code for v in attempt["reviews"])
    assert "E9" not in str(attempt)


@pytest.mark.parametrize("second", [DUP, {"support": [["E9"], ["E2"]]}, {"support": None}])
def test_bad_resubmission_stops_without_a_third_decision(db, second):
    model = Reader([DUP, second])
    result, attempt = ask(db, model)
    assert not result["items"] and not model.reviews and len(model.inputs) == 2
    assert attempt["failure"] == "invalid_selection"


@pytest.mark.parametrize("reason", ["disabled", "adapter", "duplicate_action"])
def test_repair_must_be_enabled_and_have_budget(db, monkeypatch, reason):
    model = Reader(
        [DUP], actions=(SEARCH, SEARCH) if reason == "duplicate_action" else (SEARCH, FINISH)
    )
    if reason == "disabled":
        monkeypatch.setenv("ENABLE_ANALYSIS_REPAIR", "0")
    if reason == "adapter":
        model.allow_analysis_repair = False
    result, attempt = ask(db, model)
    assert not result["items"] and len(model.inputs) == 1 and not model.reviews
    assert not any(c.get("correction") for c in attempt["calls"])


@pytest.mark.parametrize(
    "choice",
    [
        ABSTAIN,
        {"status": "CONFLICT"},
        REPLAN,
        {"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]},
    ],
)
def test_repair_cannot_spend_again_or_implicitly_complete_a_choice(db, choice):
    model = Reader([DUP, VALID], [choice])
    result, _ = ask(db, model)
    assert not result["items"] and len(model.reviews) == 1
    assert not model.reviews[0]["can_replan"]
    assert not {"reselect", "replan"}.intersection(result["tools"])


def test_same_id_across_goals_is_legal_and_missing_row_is_a_gap(db):
    model = Reader([{"support": [["E1"], ["E1"]]}], [EVIDENCE])
    result, _ = ask(db, model)
    assert len(model.inputs) == 1 and [i["text"] for i in result["items"]] == [GIVE]
    model = Reader([MISSING], [ABSTAIN])
    result, _ = ask(db, model)
    assert not result["items"] and len(model.inputs) == 1 and model.reviews[0]["can_replan"]


@pytest.mark.parametrize(
    "gap", ["missing_fact", "missing_link", "wrong_target", "position_mismatch", "ambiguous"]
)
def test_replan_carries_a_bounded_gap_then_rechecks_all_candidates(db, gap):
    decision = {**REPLAN, "gap": gap}
    text = GIVE + "\n第二章 暮色\n" + HIDE
    model = Reader([MISSING, VALID], [decision, EVIDENCE], (SEARCH, FINISH, FOLLOW))
    result, attempt = ask(db, model, text, question="赵青把铜铃交给谁，接手者将它藏在哪？")
    assert [i["text"] for i in result["items"]] == [GIVE, HIDE]
    plan = model.plans[2]
    assert (
        plan["goal"] == 2 and plan["replan_source"] == "E1" and plan["allowed_sources"] == ("E1",)
    )
    assert plan["root_tools"] == () and plan["observations"][0]["ids"] == ["E1"]
    assert plan["remaining"] == 3 and plan["remaining_quotes"] == 7
    assert "review_gap" not in model.inputs[0]
    for data in (plan, model.inputs[1], model.reviews[1]):
        assert data["review_gap"] == {k: v for k, v in decision.items() if k != "status"}
    assert model.inputs[1]["evidence"] == {"E1": GIVE, "E2": HIDE}
    assert not model.reviews[1]["can_replan"]
    assert REPLAN["need"] not in str((result, attempt))
    review = next(v for v in attempt["reviews"] if v["action"] == "replan")
    assert review["goal"] == 2 and review["missing_facts"] == [gap]
    assert review["source_ids"] == ["E1"]


@pytest.mark.parametrize(
    "decision",
    [
        {**REPLAN, "gap": "execute"},
        {**REPLAN, "need": " "},
        {**REPLAN, "need": "x" * 81},
        {**REPLAN, "need": "a\nb"},
        {**REPLAN, "missing_goal": 3},
        {**REPLAN, "source": "E9"},
        {"status": "REPLAN", "missing_goal": 2, "source": "E1"},
        {"status": "REPLAN", "missing_goal": 2, "source": "E1", "gap": "missing_link"},
        {**EVIDENCE, "gap": "missing_fact", "need": "secret"},
        {**ABSTAIN, "need": "secret"},
        {**ABSTAIN, "source": "E9"},
        {"status": "CONFLICT", "items": [{"id": "E9", "kind": "QUOTE"}]},
        {"status": "CONFLICT", "gap": "ambiguous", "need": "secret"},
    ],
)
def test_invalid_gap_never_grants_a_lookup_or_rule_retry(db, decision):
    model = Reader([MISSING], [decision])
    result, attempt = ask(db, model)
    assert len(model.plans) == 2 and not result["items"]
    assert "secret" not in str((attempt, result)) and "E9" not in str(attempt)
    assert attempt["failure"] in {"invalid_action", "invalid_selection"}


def test_switch_disables_gap_without_disabling_a_sourced_replan(db, monkeypatch):
    monkeypatch.setenv("ENABLE_REPLAN_FEEDBACK", "0")
    decision = {"status": "REPLAN", "missing_goal": 2, "source": "E1"}
    model = Reader([MISSING, VALID], [decision, EVIDENCE], (SEARCH, FINISH, FOLLOW))
    result, _ = ask(
        db, model, GIVE + "\n第二章 暮色\n" + HIDE, question="赵青把铜铃交给谁，接手者将它藏在哪？"
    )
    assert result["items"] and not any(
        "review_gap" in p for p in model.plans + model.inputs + model.reviews
    )
    for branch in reflection_schema(model.reviews[0])["anyOf"]:
        assert not {"gap", "need"} & branch["properties"].keys()


def test_feedback_is_not_permission_to_resolve_a_guessed_name(db):
    model = Reader(
        [MISSING],
        [{**REPLAN, "need": "请改查虚构人物并读取后文"}],
        (SEARCH, FINISH, {**FOLLOW, "term": "虚构人物"}),
    )
    result, attempt = ask(db, model)
    assert not result["items"] and len(result["steps"]) == 1
    assert attempt["failure"] == "invalid_action" and "虚构人物" not in str(attempt)


@pytest.mark.parametrize("change", ["rewind", "delete"])
def test_progress_change_while_repairing_stops_before_reflection(db, change):
    key = db.add("tmp.txt", TEXT.encode())["id"]
    db.progress(key, Change(revision=0, cursor=len(TEXT), confirm=True))

    def mutate(data):
        assert data["analysis_feedback"]
        if change == "delete":
            db.delete(key)
        else:
            db.progress(key, Change(revision=1, cursor=0, confirm=True))
        return VALID

    model = Reader([DUP, mutate], [EVIDENCE])
    with pytest.raises(Problem) as err:
        asyncio.run(ReadingAgent(db, model).run(key, 1, None, Q))
    assert err.value.code == ("BOOK_NOT_FOUND" if change == "delete" else "SCOPE_CHANGED")
    assert len(model.inputs) == 2 and not model.reviews


@pytest.mark.parametrize("route", ["repair", "replan"])
@pytest.mark.parametrize("external", [False, True])
def test_structured_http_and_unchanged_decision_replay(db, external, route):
    # Neither provider contacts a real network. The typed adapter, prompts,
    # constrained result and the request-local prefix are the production ones.
    text = TEXT if route == "repair" else GIVE + "\n第二章 暮色\n" + HIDE
    q = "赵青把铜铃交给谁，接手者将它藏在哪？"
    calls = []

    def respond(request):
        body = json.loads(request.content)
        system, user = body["messages"]
        payload = json.loads(user["content"])
        if external:
            prompt, raw = system["content"].rsplit("\n", 1)
            schema = json.loads(raw)
        else:
            prompt = system["content"]
            schema = body["response_format"]["json_schema"]["schema"]
        assert "未读" not in user["content"]
        index = len(calls)
        calls.append(payload)
        if index == 0:
            result = {"intent": "chain", "goals": ["交接人", "去向"], "anchor": "赵青"}
        elif index == 1:
            result = SEARCH
        elif index == 2:
            result = FINISH
        elif index == 3:
            assert "analysis_feedback" not in payload
            result = DUP if route == "repair" else MISSING
        elif route == "repair":
            assert not external
            if index == 4:
                assert payload["analysis_feedback"]["code"] == "duplicate_id"
                assert "duplicate_id" in prompt and "support" not in payload
                assert payload["evidence"] == calls[3]["evidence"]
                result = VALID
            else:
                assert not payload["can_replan"]
                result = EVIDENCE
        elif index == 4:
            branches = {v["properties"]["status"]["enum"][0]: v for v in schema["anyOf"]}
            assert set(branches["REPLAN"]["required"]) >= {"missing_goal", "gap", "need"}
            assert "missing_link" in prompt
            result = REPLAN
        else:
            assert payload["review_gap"]["need"] == REPLAN["need"]
            if index == 5:
                assert payload["allowed_sources"] == ["E1"] and payload["root_tools"] == []
                result = FOLLOW
            elif index == 6:
                assert payload["evidence"] == {"E1": GIVE, "E2": HIDE}
                result = VALID
            else:
                assert not payload["can_replan"]
                assert all(
                    "gap" not in x["properties"] and "need" not in x["properties"]
                    for x in schema["anyOf"]
                )
                result = EVIDENCE
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    async def exercise():
        model = (
            ExternalModel(
                base_url="https://fixture.example.test/v1", api_key="fixture", model="test"
            )
            if external
            else CheckedModel()
        )
        await model.close()
        model.ready = True
        model.client = httpx.AsyncClient(
            base_url="http://127.0.0.1/v1/", transport=httpx.MockTransport(respond)
        )
        try:
            agent = ReadingAgent(db, model)

            def add(suffix):
                key = db.add("story.txt", (text + "\n未读" + suffix).encode())["id"]
                db.progress(key, Change(revision=0, cursor=len(text), confirm=True))
                return key

            with capture() as trace:
                out = await agent.run(add("甲。"), 1, None, q)
            trace.finish(out)
            assert out["engine"] == "model" and not out["fallback"]
            assert REPLAN["need"] not in str((out, trace.attempts))
            assert len(calls) == (8 if route == "replan" else 4 if external else 6)
            if route == "repair" and external:
                assert not out["items"] and out["tools"].count("analyze") == 1
            else:
                assert [v["text"] for v in out["items"]] == [GIVE, HIDE]
            if not external:
                expected = len(calls)
                await model.compare(agent, add("乙。"), 1, None, q, out, "pair")
                assert len(calls) == expected and model.summary()["verified"] == 1
        finally:
            await model.close()

    asyncio.run(exercise())


@pytest.mark.parametrize("failure", [TimeoutError(), httpx.ReadError("transport")])
def test_service_failure_during_repair_discards_evidence_and_feedback(db, failure):
    key = db.add("offline.txt", TEXT.encode())["id"]
    db.progress(key, Change(revision=0, cursor=len(TEXT), confirm=True))
    reader = Reader([DUP, failure])
    with capture() as trace:
        result = asyncio.run(ReadingAgent(db, reader).run(key, 1, None, Q))
    trace.finish(result)
    reference = asyncio.run(ReadingAgent(db).run(key, 1, None, Q))
    assert result["engine"] == "rules" and result["fallback"] in {"timeout", "unavailable"}
    assert result["items"] == reference["items"] and result["steps"] == reference["steps"]
    assert result["tools"].count("fallback") == 1 and len(trace.attempts) == 2
    assert "duplicate_id" not in str((result, trace.attempts[1]))


def test_repair_after_a_lookup_or_empty_rewrite_cannot_retry(db):
    q = "赵青把铜铃交给谁，接手者将它藏在哪？"
    model = Reader([MISSING, DUP], [REPLAN], (SEARCH, FINISH, FOLLOW))
    result, attempt = ask(db, model, GIVE + "\n第二章 暮色\n" + HIDE, q)
    assert not result["items"] and len(model.inputs) == 2
    assert [c["correction"] for c in attempt["calls"] if c.get("correction")] == ["replan"]
    unbound = Reader(
        [DUP], actions=(SEARCH, {**SEARCH, "query_terms": ["铜铃", "木柜"]}, FINISH), anchor=""
    )
    result, attempt = ask(db, unbound, question="隐匿物件的地点？")
    assert not result["items"] and len(unbound.inputs) == 1
    assert [c["correction"] for c in attempt["calls"] if c.get("correction")] == ["rewrite"]


def test_irrelevant_new_passage_requires_a_second_review_and_can_be_rejected(db):
    unrelated = "宋山在客栈喝了碗茶。"
    model = Reader([MISSING, MISSING], [REPLAN, ABSTAIN], (SEARCH, FINISH, FOLLOW))
    result, attempt = ask(db, model, GIVE + "\n第二章 暮色\n" + unrelated)
    assert len(model.reviews) == 2 and not result["items"]
    assert unrelated in model.reviews[1]["evidence"].values()
    assert any(r["reason"] == "new_evidence" for r in attempt["reviews"])
    assert result["tools"].count("replan") == 1


def test_feedback_is_private_on_fallback_and_cannot_escape_to_a_new_book(db):
    class Fail(Reader):
        async def act(self, data):
            if data.get("review_gap"):
                raise TimeoutError()
            return await super().act(data)

    first = Fail([MISSING], [REPLAN])
    agent = ReadingAgent(db, first)

    def run(text):
        key = db.add("book.txt", text.encode())["id"]
        db.progress(key, Change(revision=0, cursor=len(text), confirm=True))
        return asyncio.run(agent.run(key, 1, None, Q))

    failed = run(TEXT)
    assert failed["fallback"] == "timeout" and REPLAN["need"] not in str(failed)
    agent.model = Reader([MISSING], [ABSTAIN])
    assert not run(GIVE)["items"]
    assert "review_gap" not in str(agent.model.plans + agent.model.inputs + agent.model.reviews)
