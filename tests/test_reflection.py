"""Post-planning checks use only the current pool and allow at most one repair."""

import asyncio
import json

import httpx
import pytest

from backend.agent import ReadingAgent, Span
from backend.external import ExternalModel
from backend.inference import Model
from backend.main import Change
from backend.planning import MAX_CHARS, MAX_QUOTES, MAX_STEPS, Session
from backend.storage import Store
from backend.text import Problem

GIVE = "周岚把银钥匙交给林越。"
HIDE = "林越把银钥匙藏进了第三座灯塔的石壁里。"
GAP = "\n" + "海边下起了小雨。\n" * 500 + "第一百五十章 夜航\n"
STORY = GIVE + GAP + HIDE
QUESTION = "周岚把银钥匙交给了谁，接手者将它藏在哪里？"
ROOT = {"tool": "relations"}
FOLLOW = {"tool": "search", "source": "E1", "term": "林越"}
TICKET = "船票写着渡轮靠岸时间是八点。"
LOG = "港务日志记载渡轮九点靠岸。"
WHEN = "船票和港务日志记载的渡轮靠岸时间相符吗？"


def answer(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": eid, "kind": "QUOTE"} for eid in ids],
    }


class Script:
    ready = True
    allow_reselection = True

    def __init__(self, actions, *answers):
        self.actions = actions
        self.answers = iter(answers)
        self.choices = []

    async def plan(self, data):
        index = len(data["observations"])
        return self.actions[index] if index < len(self.actions) else {"tool": "finish"}

    async def choose(self, data):
        self.choices.append(data)
        return next(self.answers)


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path, "rules")
    yield db
    db.db.close()


def ask(store, model, text=STORY, question=QUESTION, *, anchor=None, cursor=None, enabled=True):
    key = store.add("story.txt", text.encode())["id"]
    store.progress(key, Change(revision=0, cursor=cursor or len(text), confirm=True))
    selection = None
    if anchor:
        pos = text.index(anchor)
        selection = Span(pos, pos + len(anchor))
    agent = ReadingAgent(store, model)
    agent.reflection = enabled
    return asyncio.run(agent.run(key, 1, selection, question))


@pytest.mark.parametrize("anchor", [None, "周岚"])
def test_early_finish_searches_once_from_a_literal_recipient(store, anchor):
    old = Script([ROOT], answer("E1"))
    assert ask(store, old, anchor=anchor, enabled=False)["status"] == "INSUFFICIENT"
    assert old.choices[0]["evidence"] == {"E1": GIVE}

    model = Script([ROOT], answer("G1"))
    result = ask(store, model, anchor=anchor)
    assert [q["text"] for q in result["items"]] == [GIVE, HIDE]
    assert result["status"] == "EVIDENCE"
    assert len(model.choices) == 1
    payload = model.choices[0]
    root, follow = payload["observations"]
    assert root["ids"] == ["E1"] and follow["source"] == "E1" and follow["term"] == "林越"
    assert [payload["evidence"][i] for i in payload["joint_candidates"]["G1"]] == [GIVE, HIDE]
    assert result["reflection"] == [
        {"action": "search", "reason": "missing_recipient_action", "ids": ["E1"]}
    ]
    assert payload["remaining"] <= MAX_STEPS - 2
    assert len(payload["evidence"]) <= MAX_QUOTES
    assert sum(map(len, payload["evidence"].values())) <= MAX_CHARS


@pytest.mark.parametrize(
    "second,success", [(answer("G1"), True), (answer("E1"), False), (answer(), False)]
)
def test_reselection_needs_an_explicit_full_choice_and_never_repeats_search(store, second, success):
    model = Script([ROOT, FOLLOW], answer("E1"), second)
    result = ask(store, model)
    first, retry = model.choices
    missing = first["joint_candidates"]["G1"][1]
    assert retry == {**first, "review": {"reason": "incomplete_selection", "ids": [missing]}}
    assert len(result["steps"]) == 2 and result["tools"].count("select") == 2
    assert result["reflection"][0]["action"] == "reselect"
    assert [x["text"] for x in result["items"]] == ([GIVE, HIDE] if success else [])
    assert result["status"] == ("EVIDENCE" if success else "INSUFFICIENT")


@pytest.mark.parametrize("choice", [answer("G1"), answer(), answer("E1")])
def test_no_second_repair_or_retry_after_abstention(store, choice):
    model = Script([ROOT], choice)
    result = ask(store, model)
    assert len(model.choices) == 1
    assert bool(result["items"]) == (choice == answer("G1"))
    complete = Script([ROOT, FOLLOW], choice)
    if choice == answer("E1"):
        complete.allow_reselection = False
    result = ask(store, complete)
    assert len(complete.choices) == 1 and result["tools"].count("select") == 1
    assert len(result["steps"]) == 2
    assert bool(result["items"]) == (choice == answer("G1"))


@pytest.mark.parametrize("engine", ["local", "local_opt_in", "external"])
def test_provider_opt_in_only_enables_a_second_local_selection(store, monkeypatch, engine):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "0" if engine == "local" else "1")
    monkeypatch.setenv("SGLANG_BASE_URL", "http://localhost:30000/v1")
    if engine == "external":
        model = ExternalModel(base_url="https://example.test/v1", api_key="test", model="test")
    else:
        model = Model()
        model.ready = True
    calls = []

    async def respond(transport, request):
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(data)
        response = [ROOT, FOLLOW, {"tool": "finish"}, answer("E1"), answer("G1")][len(calls) - 1]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(response)}}]}
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    try:
        result = ask(store, model)
        retry = engine == "local_opt_in"
        assert len(calls) == (5 if retry else 4)
        assert ("review" in calls[-1]) == retry
        assert result["status"] == ("EVIDENCE" if retry else "INSUFFICIENT")
        assert result["fallback"] is None
    finally:
        asyncio.run(model.close())


@pytest.mark.parametrize("anchor", [None, "船票"])
@pytest.mark.parametrize("local", [True, False])
def test_comparison_finds_the_other_source_without_confusing_events(store, local, anchor):
    intro = "船票上有港务日志记载的编号。\n" * 4 + TICKET + GAP
    for last in [LOG, LOG.replace("靠岸", "离港"), LOG.replace("港务日志", "船票"), "海风很大。"]:
        model = None if local else Script([{"tool": "search"}], answer("G1"))
        result = ask(store, model, intro + last, WHEN, anchor=anchor)
        assert [i["text"] for i in result["items"]] == ([TICKET, LOG] if last == LOG else [])
        if last == LOG:
            first, second = result["steps"]
            assert second["source"] in first["ids"]
            assert result["reflection"][0]["reason"] == "missing_time_source"
            assert result["engine"] == ("rules" if local else "model")


def test_comparison_reselects_only_from_verified_candidates(store):
    model = Script([{"tool": "search"}], answer("E1"), answer("G1"))
    result = ask(store, model, TICKET + "\n" + LOG, WHEN)
    assert len(model.choices) == 2 and len(result["steps"]) == 1
    assert [q["text"] for q in result["items"]] == [TICKET, LOG]
    assert result["reflection"][0]["action"] == "reselect"


@pytest.mark.parametrize(
    "text",
    [
        GIVE + "\n另一个林越住在灯塔。\n" + HIDE,
        GIVE + "\n林越把银钥匙藏进了船舱。\n" + HIDE,
        GIVE + "\n林越把银钥匙交给许芒。\n" + HIDE,
        GIVE + "\n" + HIDE.replace("银钥匙", "铜钥匙"),
        GIVE.replace("银钥匙", "铜钥匙") + "\n" + HIDE,
    ],
)
def test_cannot_repair_conflicting_or_unverified_links(store, text):
    model = Script([ROOT])
    result = ask(store, model, text)
    assert result["status"] == "INSUFFICIENT" and not model.choices
    assert len(result["steps"]) <= 2
    assert result["fallback"] is None


@pytest.mark.parametrize("other", ["十点", "下午九点", "九点十五分"])
def test_cannot_hide_conflicting_times_through_selection(store, other):
    text = "\n".join([TICKET, LOG, LOG.replace("九点", other)])
    for model in (None, Script([{"tool": "search"}])):
        result = ask(store, model, text, WHEN)
        assert not result["items"]
        assert result["reflection"][0]["reason"] == "conflicting_times"


@pytest.mark.parametrize("report", ["计划九点", "没有九点", "据说九点"])
def test_unconfirmed_record_is_not_a_time_source(store, report):
    text = TICKET + "\n" + LOG.replace("九点", report)
    assert ask(store, None, text, WHEN)["status"] == "INSUFFICIENT"


def test_valid_but_unrelated_id_does_not_trigger_reselection(store):
    class Unrelated(Script):
        async def choose(self, data):
            self.choices.append(data)
            other = next(
                eid for eid, quote in data["evidence"].items() if quote not in (GIVE, HIDE)
            )
            return answer(other)

    model = Unrelated([ROOT, FOLLOW])
    result = ask(store, model)
    assert result["status"] == "INSUFFICIENT" and len(model.choices) == 1
    assert result["fallback"] is None


def test_replacing_an_unread_suffix_preserves_search_trace(store):
    results = []
    for tail in (HIDE, "林越把银钥匙交给陌生人。"):
        result = ask(store, Script([ROOT]), GIVE + "\n" + tail, cursor=len(GIVE))
        assert result["status"] == "INSUFFICIENT"
        assert result["reflection"][-1]["reason"] == "no_new_evidence"
        assert "银钥匙" not in str(result)
        results.append({k: v for k, v in result.items() if k != "book_id"})
    assert results[0] == results[1]


@pytest.mark.parametrize("reason", ["duplicate", "steps", "chars", "quotes"])
def test_repair_shares_the_original_budget_and_deduplication(store, monkeypatch, reason):
    actions = [ROOT]
    if reason == "duplicate":
        actions.append(FOLLOW)
    else:
        limit = {"steps": "MAX_STEPS", "chars": "MAX_CHARS", "quotes": "MAX_QUOTES"}[reason]
        # The first relations step normally reserves half the quote and char budget.
        if reason == "steps":
            monkeypatch.setattr("backend.planning.MAX_STEPS", 1)
        else:
            monkeypatch.setattr(
                "backend.planning." + limit, 2 if reason == "quotes" else len(GIVE) * 2
            )
            actions.append({"tool": "first"})
    first = "周岚在船上迎来了晚霞。"
    assert len(first) == len(GIVE)
    result = ask(store, Script(actions), first + "\n" + GIVE)
    assert result["status"] == "INSUFFICIENT" and result["fallback"] is None
    assert len(result["steps"]) == len(actions)
    assert result["reflection"][-1]["reason"] == (
        "duplicate" if reason == "duplicate" else "budget"
    )


@pytest.mark.parametrize("stage", ["search", "reselect"])
def test_progress_change_aborts_even_before_the_next_decision(store, monkeypatch, stage):
    class Rollback(Script):
        async def choose(self, data):
            if "review" in data:
                store.progress(store.books()[0]["id"], Change(revision=1, cursor=0, confirm=True))
            return await super().choose(data)

    model = Rollback([ROOT, FOLLOW], answer("E1"), answer("G1"))
    if stage == "search":
        model = Script([ROOT])
        execute = Session.execute

        def rewind(session, action, **kwargs):
            step = execute(session, action, **kwargs)
            if action.source:
                store.progress(
                    session.tools.prefix.scope.book_id, Change(revision=1, cursor=0, confirm=True)
                )
            return step

        monkeypatch.setattr(Session, "execute", rewind)
    with pytest.raises(Problem) as exc:
        ask(store, model)
    assert exc.value.status == 409
    if stage == "search":
        assert not model.choices


@pytest.mark.parametrize("failure", ["invalid_selection", "timeout"])
def test_reselection_failure_discards_the_model_plan(store, monkeypatch, failure):
    class Broken(Script):
        async def choose(self, data):
            if "review" in data and failure == "timeout":
                await asyncio.sleep(1)
            return await super().choose(data)

    monkeypatch.setattr("backend.agent.REQUEST_SECONDS", 0.04)
    model = Broken([ROOT, FOLLOW], answer("E1"), answer("E9"))
    result = ask(store, model)
    baseline = ask(store, None)
    assert result["fallback"] == failure and result["engine"] == "rules"
    assert result["steps"] == baseline["steps"] and result["items"] == baseline["items"]
    assert result["reflection"] == baseline["reflection"]
