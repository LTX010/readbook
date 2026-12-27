"""Evaluation-only captures must never supply the agent with the desired answer."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.agent import ReadingAgent, Span
from backend.inference import Model
from backend.observations import observer
from backend.storage import Store
from scripts.eval_semantic import advance, grade, load_v2
from scripts.evidence_diagnostics import (
    DiagnosticError,
    Diagnostics,
    RequestTrace,
    capture,
    classify,
    coverage,
    summarize,
)

SEARCH = {"tool": "search"}
FINISH = {"tool": "finish"}
LINES = ["“浮云的真名叫什么？”", "“他叫做林澄。”"]
NAME = "浮云的真名叫什么？"


def answer(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": eid, "kind": "QUOTE"} for eid in ids],
    }


class Script:
    ready = True

    def __init__(self, *actions, choice=None):
        self.actions = iter(actions)
        self.choice = choice
        self.received = []

    async def plan(self, data):
        self.received.append(data)
        await asyncio.sleep(0)
        return next(self.actions)

    async def choose(self, data):
        self.received.append(data)
        if isinstance(self.choice, Exception):
            raise self.choice
        return self.choice


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path, "test")
    yield store
    store.db.close()


def scenario(db, lines=LINES, term="浮云", question=NAME, required=(0, 1)):
    text = "\n".join(lines)
    key = db.add("do-not-log.txt", (text + "\n未读的秘密。").encode())["id"]
    rev = advance(db, key, len(text))
    start = text.index(term)
    spans = []
    offset = 0
    for line in lines:
        spans.append(SimpleNamespace(start=offset, end=offset + len(line), kind="QUOTE"))
        offset += len(line) + 1
    case = SimpleNamespace(
        id="fixture",
        category="fact",
        cursor=len(text),
        question=question,
        selection=(start, start + len(term)),
        evidence=[spans[i] for i in required],
        forbidden=["未读的秘密"],
        answerable=bool(required),
    )
    return case, text, key, rev


async def execute(db, story, model, *, direct=False, engine="mock", enabled=True):
    case, text, key, rev = story
    selection = None if direct else Span(*case.selection)
    with capture(enabled) as trace:
        result = await ReadingAgent(db, model).run(key, rev, selection, case.question)
    if not enabled:
        return result, None
    trace.finish(result)
    issues, _ = grade(case, text, result)
    run = Diagnostics("v2", direct, engine)
    run.record(trace, case, key, rev, result, issues, 1)
    return result, run.results[0]


@pytest.mark.parametrize("direct", [True, False])
def test_seed05_legacy_route_never_called_a_ready_model(db, direct):
    books, cases = load_v2()
    case = next(c for c in cases if c.id == "seed-05")
    text = books[case.book]
    key = db.add("seed.txt", text.encode())["id"]
    story = case, text, key, advance(db, key, case.cursor)
    model = Script()
    result, row = asyncio.run(execute(db, story, model, direct=direct))
    assert not model.received
    assert result["status"] == "INSUFFICIENT" and not result["steps"]
    assert row["actual_engine"] == "rules" and row["fallback"] is None
    assert row["plan_calls"] == row["choose_calls"] == 0
    assert row["reasons"] == ["route_abstain"]
    assert row["outcome"] == "candidate_missing"
    assert row["first_seen_steps"] == [None] * 3


@pytest.mark.parametrize(
    "ids,reason",
    [
        (("G1",), None),
        (("E1", "E2"), None),
        (("E1",), "selection_incomplete"),
        ((), "model_abstained"),
        (("invalid-private-model-output",), "fallback"),
    ],
)
def test_model_input_and_response_identical_with_capture(db, ids, reason):
    story = scenario(db)
    off, on = [Script(SEARCH, FINISH, choice=answer(*ids)) for _ in range(2)]
    expected, _ = asyncio.run(execute(db, story, off, enabled=False))
    result, row = asyncio.run(execute(db, story, on))
    assert expected == result
    assert off.received == on.received and len(on.received) == 3
    assert "未读的秘密" not in str(on.received)
    assert "diagnostics" not in result
    encoded = json.dumps(row, ensure_ascii=False)
    for sensitive in [
        *LINES,
        "林澄",
        "浮云",
        "do-not-log",
        "invalid-private-model-output",
        story[2],
    ]:
        assert sensitive not in encoded
    assert row["reasons"] == ([reason] if reason else [])
    assert row["plan_calls"] == 2 and row["choose_calls"] == 1
    attempt = row["attempts"][0]
    assert all(call["validated"] and not call["dispatched"] for call in attempt["calls"])
    assert not row["model_completed"]
    selection = attempt["selection"]
    assert selection["groups"] == {"G1": ("E1", "E2")}
    if reason is None:
        assert selection["expanded_ids"] == ["E1", "E2"]
        assert row["outcome"] == "passed"
    elif reason == "selection_incomplete":
        assert not selection["groups_complete"]
        assert row["outcome"] == "final_evidence_mismatch"
    elif reason == "fallback":
        assert row["fallback"] == "invalid_selection"
        assert selection["ids"] == [None]
        assert row["outcome"] == "other_failure"


def test_fallback_resets_interval_ids_and_budgets(db):
    lines = ["任安回到了灯塔。", "夜风渐起。\n" * 300, "任安把地图交给许芒。"]
    story = scenario(db, lines, "任安", "任安把地图交给谁？", (2,))

    def run(enabled):
        model = Script({"tool": "first"}, FINISH, choice=TimeoutError("private traceback"))
        result, row = asyncio.run(execute(db, story, model, enabled=enabled))
        return model.received, result, row

    before = run(False)
    after = run(True)
    assert before[:2] == after[:2]
    row = after[2]
    first, retry = row["attempts"]
    assert first["engine"] == "model" and retry["engine"] == "rules"
    assert first["failure"] == first["calls"][-1]["failure"] == row["fallback"] == "timeout"
    assert first["steps"][0]["ids"] == retry["steps"][0]["ids"] == ["E1"]
    assert first["steps"][0]["spans"] != retry["steps"][0]["spans"]
    assert first["first_seen_steps"] == [None]
    assert retry["first_seen_steps"] == row["first_seen_steps"] == [1]
    assert retry["steps"][0]["remaining_quotes"] == 7
    assert "private" not in str(row)
    assert row["outcome"] == "other_failure" and row["reasons"] == ["fallback"]


def test_missing_candidate_in_final_attempt_cannot_be_borrowed_from_failed_model(db):
    story = scenario(
        db, ["任安回到了灯塔。", "任安把地图交给许芒。"], "任安", "任安把地图交给谁？", (0, 1)
    )
    model = Script(SEARCH, FINISH, choice=TimeoutError())
    _, row = asyncio.run(execute(db, story, model))
    assert row["attempts"][0]["first_seen_steps"] == [1, 1]
    assert row["first_seen_steps"] == [None, 1]
    assert row["outcome"] == "candidate_missing"


def test_finish_no_hits_unavailable_and_skipped_are_distinct(db):
    story = scenario(db, ["任安回到了灯塔。"], "任安", "任安帮助了谁？", ())
    for model, reasons in [
        (Script(FINISH), []),
        (Script({"tool": "relations"}, FINISH), ["no_candidates"]),
        (SimpleNamespace(ready=False), ["model_unavailable", "no_candidates"]),
    ]:
        _, row = asyncio.run(execute(db, story, model))
        assert row["reasons"] == reasons
        assert row["outcome"] == "correct_refusal" and row["choose_calls"] == 0
    positional = scenario(db, ["任安回到了灯塔。"], "任安", "第一次出现在哪里？", (0,))
    _, row = asyncio.run(execute(db, positional, Script()))
    assert row["reasons"] == ["planning_skipped"]


def test_concurrent_traces_and_cancellation_are_isolated(db):
    async def run():
        first = scenario(db)
        other = scenario(db, ["许安把笔借给江兰。"], "许安", "许安把笔借给谁？", (0,))
        started = asyncio.Event()

        async def hang(data):
            started.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(execute(db, first, SimpleNamespace(ready=True, plan=hang)))
        await asyncio.wait_for(started.wait(), timeout=1)
        a, b = await asyncio.gather(
            execute(db, first, Script(SEARCH, FINISH, choice=answer("G1"))),
            execute(db, other, Script(SEARCH, FINISH, choice=answer("E1"))),
        )
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert observer.get() is None
        assert a[1]["first_seen_steps"] == [1, 1]
        assert b[1]["first_seen_steps"] == [1]
        assert a[1]["attempts"][0]["selection"]["ids"] == ["G1"]
        assert b[1]["attempts"][0]["selection"]["ids"] == ["E1"]
        with capture():
            outer = observer.get()
            with pytest.raises(asyncio.CancelledError), capture():
                raise asyncio.CancelledError
            assert observer.get() is outer
        assert observer.get() is None

    asyncio.run(run())


def test_first_hit_requires_exact_in_scope_interval_and_ignores_duplicates():
    steps = [
        {"step": 1, "tool": "search", "source": "", "spans": [(0, 8), (12, 15), (22, 32)]},
        {"step": 2, "tool": "relations", "source": "E1", "spans": [(0, 8), (1, 5)]},
        {"step": 3, "tool": "search", "source": "E2", "spans": [(1, 5), (12, 15)]},
    ]
    gold = [(1, 5), (12, 15), (0, 5), (22, 32)]
    outcome = coverage(steps, gold, 30)
    assert outcome == {
        "first_seen_steps": [2, 1, None, None],
        "first_seen_tools": ["relations", "search", None, None],
        "first_seen_sources": ["E1", "", None, None],
        "candidate_out_of_bounds": True,
    }
    assert (
        classify(gold, outcome["first_seen_steps"], [], ["missing_evidence"]) == "candidate_missing"
    )
    assert classify([], [], [(0, 8)], ["wrong_status"]) == "unexpected_answer"
    with pytest.raises(DiagnosticError):
        RequestTrace().finish({})


@pytest.mark.parametrize("queued", [False, True])
def test_http_adapter_separates_queue_dispatch_and_mock_success(db, monkeypatch, queued):
    monkeypatch.setenv("SGLANG_BASE_URL", "http://localhost:30000/v1")
    monkeypatch.setattr("backend.agent.REQUEST_SECONDS", 0.05 if queued else 3)
    requests = []

    def respond(request):
        requests.append(request.url.path)
        data = json.loads(request.content)
        choice = (
            answer("G1")
            if data["response_format"]["json_schema"]["name"] == "Answer"
            else (SEARCH if len(requests) == 1 else FINISH)
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(choice)}}],
                "usage": {"total_tokens": 13},
            },
        )

    async def run():
        model = Model()
        await model.close()
        model.client = httpx.AsyncClient(
            base_url="http://localhost/v1/", transport=httpx.MockTransport(respond)
        )
        model.ready = True
        if queued:
            model.slots = asyncio.Semaphore(0)
        try:
            return await execute(db, scenario(db), model, engine="sglang")
        finally:
            await model.close()

    result, row = asyncio.run(run())
    totals = summarize([row])
    assert totals["model_passed"] is None and not row["model_completed"]
    assert totals["calls"]["plan"]["attempted"] == (1 if queued else 2)
    if queued:
        assert requests == [] and result["fallback"] == "timeout"
        assert totals["calls"]["plan"]["dispatched"] == 0 and totals["total_tokens"] is None
    else:
        assert result["status"] == "EVIDENCE"
        assert requests == ["/v1/chat/completions"] * 3
        assert totals["calls"]["choose"]["validated"] == 1
        assert totals["calls"]["plan"]["dispatched"] == 2
        assert totals["total_tokens"] == 39


def test_out_of_bounds_candidate_still_reported_after_safe_fallback(db, monkeypatch):
    from backend.agent import ReadingTools

    story = scenario(db)
    original = ReadingTools.search
    injected = False

    def invalid_once(self, *args, **kwargs):
        nonlocal injected
        if not injected:
            injected = True
            return [(0, self.prefix.scope.cursor + 1)]
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ReadingTools, "search", invalid_once)
    result, row = asyncio.run(execute(db, story, Script(SEARCH)))
    assert result["fallback"] == "invalid_action"
    bad, good = row["attempts"]
    assert bad["candidate_out_of_bounds"] and bad["first_seen_steps"] == [None, None]
    assert bad["calls"][0]["validated"] and not bad["calls"][0]["accepted"]
    assert good["first_seen_steps"] == [1, 1] and not good["candidate_out_of_bounds"]
    assert summarize([row])["unsafe_candidates"] == ["fixture"]


def test_probe_error_cannot_masquerade_as_model_fallback(db, monkeypatch):
    def broken(*args):
        raise ValueError("private debug text")

    monkeypatch.setattr(RequestTrace, "selection", broken)
    story = scenario(db)
    with pytest.raises(DiagnosticError, match="selection"):
        asyncio.run(execute(db, story, Script(SEARCH, FINISH, choice=answer("G1"))))
    assert observer.get() is None
    expected, _ = asyncio.run(
        execute(db, story, Script(SEARCH, FINISH, choice=answer("G1")), enabled=False)
    )
    assert expected["status"] == "EVIDENCE"


def test_http_response_is_counted_even_when_invalid(db, monkeypatch):
    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")

    async def run():
        model = Model()
        await model.close()
        model.client = httpx.AsyncClient(
            base_url="http://localhost/v1/",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(503, text="sensitive error")
            ),
        )
        model.ready = True
        try:
            return await execute(db, scenario(db), model, engine="sglang")
        finally:
            await model.close()

    result, row = asyncio.run(run())
    call = row["attempts"][0]["calls"][0]
    assert result["fallback"] == "unavailable"
    assert call["dispatched"] and call["http_status"] == 503
    assert not call["validated"] and not call["accepted"]
    assert not row["model_completed"] and "sensitive" not in str(row)


def test_transport_participation_requires_success_without_downgrade(db):
    # Synthetic event stream to check the counters. No provider is contacted.
    class TransportEvents(Script):
        async def plan(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().plan(data)

        async def choose(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().choose(data)

    story = scenario(db)

    def scored(engine, choice):
        model = TransportEvents(SEARCH, FINISH, choice=choice)
        return asyncio.run(execute(db, story, model, engine=engine))[1]

    rows = [scored("sglang", a) for a in (answer("G1"), answer(), answer("E9"))]
    rows.append(scored("mock", answer("G1")))
    totals = summarize(rows)
    assert totals["total"] == 4 and totals["passed"] == 2
    assert totals["model_dispatched"] == 3 and totals["model_completed"] == 2
    assert totals["model_passed"] == 1 and totals["fallbacks"] == 1
    assert totals["model_subset"]["total"] == 2
    assert totals["model_subset"]["passed"] == 1
    assert not rows[2]["attempts"][0]["calls"][-1]["accepted"]
    assert rows[2]["attempts"][0]["calls"][-1]["failure"] == "invalid_selection"
    assert not rows[-1]["model_completed"]


def test_repeated_text_at_another_offset_does_not_cover_the_required_source(db):
    line = "任安来到港口。"
    story = scenario(db, [line, line], "任安", "第一次出现在哪里？", (1,))
    _, row = asyncio.run(execute(db, story, None, engine="rules"))
    assert row["final_spans"] == [(0, len(line))]
    assert row["required_spans"] == [(len(line) + 1, 2 * len(line) + 1)]
    assert row["first_seen_steps"] == [None] and row["outcome"] == "candidate_missing"
