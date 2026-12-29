"""Evaluation-only captures must never supply the agent with the desired answer."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.agent import ReadingAgent
from backend.reading_agent.contracts import Rejected, Span
from backend.reading_agent.llm.sglang import Model
from backend.reading_agent.observations import observer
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
from tests.agent.workflow import WorkflowStub

SEARCH = {"tool": "search"}
FINISH = {"tool": "finish"}
LINES = ["“浮云的真名叫什么？”", "“他叫做林澄。”"]
NAME = "浮云的真名叫什么？"


def answer(*ids):
    return {
        "status": "EVIDENCE" if ids else "INSUFFICIENT",
        "items": [{"id": eid, "kind": "QUOTE"} for eid in ids],
    }


class Script(WorkflowStub):
    def __init__(self, *actions, choice=None):
        super().__init__(steps=min(3, max(1, len(actions))))
        self.actions = iter(actions)
        self.choice = choice
        self.received = []

    async def act(self, data):
        self.received.append(data)
        await asyncio.sleep(0)
        return next(self.actions)

    async def reflect(self, data):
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
def test_seed05_reaches_the_v2_planner_before_model_abstention(db, direct):
    books, cases = load_v2()
    case = next(c for c in cases if c.id == "seed-05")
    text = books[case.book]
    key = db.add("seed.txt", text.encode())["id"]
    story = case, text, key, advance(db, key, case.cursor)
    model = Script(FINISH)
    result, row = asyncio.run(execute(db, story, model, direct=direct))
    assert len(model.received) == 1
    assert result["status"] == "INSUFFICIENT" and not result["steps"]
    assert row["actual_engine"] == "model" and row["fallback"] is None
    assert row["understand_calls"] == row["act_calls"] == 1
    assert row["reflect_calls"] == 0 and row["reasons"] == []
    assert row["outcome"] == "candidate_missing"
    assert row["first_seen_steps"] == [None] * 3


@pytest.mark.parametrize("direct", [True, False])
def test_ready_model_skipped_by_future_route_is_not_a_refusal_or_a_miss(db, direct):
    story = scenario(db, question="浮云的结局是什么？", required=())
    result, row = asyncio.run(execute(db, story, Script(), direct=direct))
    assert result["engine"] == "rules" and result["fallback"] is None
    assert row["model_ready"] and row["initial_intent"] == row["intent"] == "abstain"
    assert row["attempts"][0]["calls"] == row["attempts"][0]["steps"] == []
    assert row["reasons"] == ["route_abstain"] and row["outcome"] == "correct_refusal"


def test_complete_group_rejected_after_selection_keeps_rejection_stage(db, monkeypatch):
    story = scenario(db)
    monkeypatch.setattr(
        "backend.reading_agent.runtime.orchestrator.model_citations", lambda session, spans: []
    )
    result, row = asyncio.run(execute(db, story, Script(SEARCH, FINISH, choice=answer("G1"))))
    assert result["items"] == [] and result["fallback"] is None
    (attempt,) = row["attempts"]
    assert attempt["selection"]["groups_complete"] and row["first_seen_steps"] == [1, 1]
    assert row["rejected_at"] == "verify_selection" and row["reasons"] == ["verification_rejected"]
    assert row["outcome"] == "final_evidence_mismatch"


@pytest.mark.parametrize(
    "ids,reason",
    [
        (("G1",), None),
        (("E1", "E2"), None),
        (("E1",), "selection_incomplete"),
        ((), "model_abstained"),
        (("invalid-private-model-output",), "safety_block"),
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
    assert row["act_calls"] == 2 and row["reflect_calls"] == 1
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
    elif reason == "safety_block":
        assert row["fallback"] is None and not result["items"]
        assert selection["ids"] == [None]
        assert row["outcome"] == "final_evidence_mismatch"


@pytest.mark.parametrize("ids", [("G1", "E1"), ("E1", "E1", "E2")])
def test_repeated_member_is_not_a_complete_group_even_after_expansion(db, ids):
    story = scenario(db)
    off, on = [Script(SEARCH, FINISH, choice=answer(*ids)) for _ in range(2)]
    expected, _ = asyncio.run(execute(db, story, off, enabled=False))
    result, row = asyncio.run(execute(db, story, on))
    assert result == expected and off.received == on.received
    assert result["fallback"] is None and not result["items"]
    (failed,) = row["attempts"]
    selection = failed["selection"]
    assert selection["expanded_ids"].count("E1") == 2
    assert not selection["groups_complete"]
    assert row["reasons"] == ["safety_block"]


def test_reselection_conflict_supersedes_the_first_partial_selection(db, monkeypatch):
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")

    class Retry(Script):
        allow_reselection = True

        async def reflect(self, data):
            self.received.append(data)
            return {"status": "CONFLICT"} if "review" in data else answer("E1")

    story = scenario(db)
    off, on = Retry(SEARCH, FINISH), Retry(SEARCH, FINISH)
    expected, _ = asyncio.run(execute(db, story, off, enabled=False))
    result, row = asyncio.run(execute(db, story, on))
    assert result == expected and off.received == on.received
    assert result["status"] == "INSUFFICIENT" and result["fallback"] is None
    (attempt,) = row["attempts"]
    assert [s["decision"] for s in attempt["selections"]] == ["EVIDENCE", "CONFLICT"]
    assert attempt["selection"] == attempt["selections"][-1]
    assert row["reasons"] == ["model_conflict"]
    assert row["outcome"] == "final_evidence_mismatch" and row["rejected_at"] is None


def test_unknown_failure_and_review_text_stay_out_of_diagnostics(db):
    private = "private_adapter_message"
    story = scenario(db)
    model = Script(SEARCH, FINISH, choice=Rejected(private))
    result, row = asyncio.run(execute(db, story, model))
    assert result["fallback"] is None and private not in str(result)
    assert row["attempts"][0]["failure"] == "unknown"
    assert private not in str([row, summarize([row])])
    trace = RequestTrace()
    trace.begin("model")
    trace.record_review(
        {"code": "missing_fact", "reason": private, "missing_facts": ["time_source", private]}
    )
    (review,) = trace.attempts[0]["reviews"]
    assert review["code"] == "missing_fact" and review["reason"] == "unknown"
    assert review["missing_facts"] == ["time_source", "unknown"]


def test_fallback_resets_interval_ids_and_budgets(db):
    lines = ["任安回到了灯塔。", "夜风渐起。\n" * 300, "任安把地图交给许芒。"]
    story = scenario(db, lines, "任安", "任安第一次出现在哪里？", (0,))

    def run(enabled):
        model = Script({"tool": "relations"}, FINISH, choice=TimeoutError("private traceback"))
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
        db, ["任安回到了灯塔。", "任安把地图交给许芒。"], "任安", "任安第一次出现在哪里？", (0, 1)
    )
    model = Script(SEARCH, FINISH, choice=TimeoutError())
    _, row = asyncio.run(execute(db, story, model))
    assert row["attempts"][0]["first_seen_steps"] == [1, 1]
    assert row["first_seen_steps"] == [1, None]
    assert row["outcome"] == "candidate_missing"


def test_finish_no_hits_unavailable_and_position_planning_are_distinct(db):
    story = scenario(db, ["任安回到了灯塔。"], "任安", "任安帮助了谁？", ())
    for model, reasons in [
        (Script(FINISH), []),
        (Script({"tool": "relations"}, FINISH), ["no_candidates"]),
        (SimpleNamespace(ready=False), ["model_unavailable"]),
    ]:
        _, row = asyncio.run(execute(db, story, model))
        assert row["reasons"] == reasons
        assert row["outcome"] == "correct_refusal" and row["reflect_calls"] == 0
    positional = scenario(db, ["任安回到了灯塔。"], "任安", "第一次出现在哪里？", (0,))
    _, row = asyncio.run(execute(db, positional, Script({"tool": "first"}, choice=answer("E1"))))
    assert row["act_calls"] == row["reflect_calls"] == 1
    assert row["reasons"] == []


def test_concurrent_traces_and_cancellation_are_isolated(db):
    async def run():
        first = scenario(db)
        other = scenario(db, ["许安把笔借给江兰。"], "许安", "许安把笔借给谁？", (0,))
        started = asyncio.Event()

        async def hang(data):
            started.set()
            await asyncio.Event().wait()

        tasks = []
        for enabled in (False, True):
            started.clear()
            tasks.append(
                asyncio.create_task(execute(db, first, WorkflowStub(act=hang), enabled=enabled))
            )
            await asyncio.wait_for(started.wait(), timeout=1)
        a, b = await asyncio.gather(
            execute(db, first, Script(SEARCH, FINISH, choice=answer("G1"))),
            execute(db, other, Script(SEARCH, FINISH, choice=answer("E1"))),
        )
        for task in tasks:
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
            with capture(False):
                assert observer.get() is None
            assert observer.get() is outer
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
        stage = data["response_format"]["json_schema"]["name"]
        choice = {
            "TaskPlan": {"intent": "search", "goals": ["查姓名"]},
            "ToolAction": SEARCH,
            "Analysis": {"support": [["E1", "E2"]]},
            "Reflection": answer("G1"),
        }[stage]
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
    assert totals["calls"]["understand"]["attempted"] == 1
    if queued:
        assert requests == [] and result["fallback"] == "timeout"
        assert totals["calls"]["understand"]["dispatched"] == 0 and totals["total_tokens"] is None
    else:
        assert result["status"] == "EVIDENCE"
        assert requests == ["/v1/chat/completions"] * 4
        assert totals["calls"]["reflect"]["validated"] == 1
        assert totals["calls"]["act"]["dispatched"] == 1
        assert totals["total_tokens"] == 52


def test_out_of_bounds_candidate_reported_without_fallback(db, monkeypatch):
    from backend.reading_agent.tools.search import ReadingTools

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
    assert result["fallback"] is None and not result["items"]
    (bad,) = row["attempts"]
    assert bad["candidate_out_of_bounds"] and bad["first_seen_steps"] == [None, None]
    assert bad["calls"][-1]["operation"] == "act"
    assert bad["calls"][-1]["validated"] and not bad["calls"][-1]["accepted"]
    assert "safety_block" in row["reasons"]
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
        async def understand(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().understand(data)

        async def analyze(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().analyze(data)

        async def act(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().act(data)

        async def reflect(self, data):
            observer.get().dispatch()
            observer.get().response(True, 200)
            return await super().reflect(data)

    story = scenario(db)

    def scored(engine, choice):
        model = TransportEvents(SEARCH, FINISH, choice=choice)
        return asyncio.run(execute(db, story, model, engine=engine))[1]

    rows = [scored("sglang", a) for a in (answer("G1"), answer(), answer("E9"))]
    rows.append(scored("mock", answer("G1")))
    totals = summarize(rows)
    assert totals["total"] == 4 and totals["passed"] == 2
    assert totals["model_dispatched"] == 3 and totals["model_completed"] == 2
    assert totals["model_passed"] == 1 and totals["fallbacks"] == 0
    assert totals["calls"]["understand"]["network_success"] == 3
    assert totals["calls"]["reflect"]["network_success"] == 2
    assert summarize([rows[-1]])["calls"]["act"]["network_success"] == 0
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


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("decision", ["EVIDENCE", "INSUFFICIENT", "CONFLICT", "timeout"])
def test_v2_capture_is_passive_and_counts_real_adapter_boundaries(db, direct, decision):
    from unittest.mock import AsyncMock

    story = scenario(db, ["任安把地图交给许芒。"], "任安", "任安把地图交给谁？", (0,))

    def run(enabled):
        adapter = SimpleNamespace(
            ready=True,
            understand=AsyncMock(
                return_value={"intent": "relations", "anchor": "任安", "goals": ["查找收件人"]}
            ),
            act=AsyncMock(return_value=SEARCH),
            analyze=AsyncMock(return_value={"support": [["E1"]]}),
            reflect=AsyncMock(
                side_effect=TimeoutError if decision == "timeout" else None,
                return_value=answer("E1") if decision == "EVIDENCE" else {"status": decision},
            ),
        )
        result, row = asyncio.run(execute(db, story, adapter, enabled=enabled, direct=direct))
        stages = [adapter.understand, adapter.act, adapter.analyze, adapter.reflect]
        return [stage.await_args_list for stage in stages], result, row

    original = run(False)
    observed = run(True)
    assert original[:2] == observed[:2]
    inputs, result, row = observed
    assert all(len(stage) == 1 for stage in inputs)
    assert "未读的秘密" not in str(inputs)
    assert all(token not in str(row) for token in ("任安", "许芒", "查找收件人"))
    assert not row["model_completed"]
    assert row["reflect_calls"] == 1 and row["act_calls"] == 1
    assert [c["operation"] for c in row["attempts"][0]["calls"]] == [
        "understand",
        "act",
        "analyze",
        "reflect",
    ]
    if decision == "timeout":
        assert result["fallback"] == "timeout" and len(row["attempts"]) == 2
        assert row["attempts"][0]["calls"][-1]["failure"] == "timeout"
    else:
        assert not result["fallback"] and len(row["attempts"]) == 1
        assert row["attempts"][0]["selections"][0]["decision"] == decision
        assert ("model_abstained" in row["reasons"]) == (decision == "INSUFFICIENT")
        assert ("model_conflict" in row["reasons"]) == (decision == "CONFLICT")
        assert (row["outcome"] == "passed") == (decision == "EVIDENCE")


def test_v2_retry_and_events_are_separate_from_lookup_and_final_selection(db):
    # Exercise the observer interface independently of the enabled runtime policy.
    case, _, key, revision = scenario(db)
    spans = tuple((q.start, q.end) for q in case.evidence)
    hits = tuple((f"E{i}", span, case.cursor, ()) for i, span in enumerate(spans, 1))
    with capture() as trace:
        tap = observer.get()
        tap.route("workflow", None, True)
        tap.begin("model")
        tap.call("understand")
        tap.validated("search")
        tap.call("act")
        tap.validated("events")
        tap.step("events", "", hits, 3, "hit")
        tap.call("analyze")
        tap.validated("support")
        groups = (("G1", ("E1", "E2")),)
        tap.call("reflect")
        tap.validated("EVIDENCE")
        tap.selection(("E1",), groups)
        tap.record_review(
            {
                "code": "incomplete_selection",
                "action": "reselect",
                "missing_ids": ["E2", "private model output"],
                "eligible": True,
                "remaining": 3,
                "prompt": case.question,
            }
        )
        tap.call("reselect")
        tap.validated("EVIDENCE")
        tap.selection(("G1",), groups)
        tap.stage("initial", spans)
        tap.stage("verify_selection", spans)
        tap.stage("verify", spans)
    response = {
        "tools": [
            "understand",
            "plan",
            "events",
            "analyze",
            "reflect",
            "select",
            "reselect",
            "select",
            "verify",
        ],
        "steps": [{"tool": "events", "source": "", "ids": ["E1", "E2"]}],
        "engine": "model",
        "intent": "search",
        "status": "EVIDENCE",
        "fallback": None,
        "items": [{"start": a, "end": b} for a, b in spans],
    }
    trace.finish(response)
    run = Diagnostics("v2", False, "mock")
    run.record(trace, case, key, revision, response, [], 1)
    row = run.results[0]
    attempt = row["attempts"][0]
    assert row["reselect_calls"] == 1 and row["replan_calls"] == 0
    assert [s["ids"] for s in attempt["selections"]] == [["E1"], ["G1"]]
    assert attempt["reviews"][0]["missing_ids"] == ["E2"]
    assert attempt["selection"]["expanded_spans"] == list(spans)
    assert case.question not in str(row) and "private" not in str(row)
    totals = summarize([row])
    assert totals["events"] == {"triggered": 1, "passed": 1, "outcomes": {"hit": 1}}
    assert all(totals["reselect"][k] == 1 for k in ("eligible", "triggered", "calls", "passed"))
    assert totals["replan"]["triggered"] == 0
    assert totals["calls"]["reselect"]["network_success"] == 0


def test_input_bounds_count_even_when_candidate_itself_is_visible():
    step = {"step": 1, "tool": "events", "source": "", "spans": [(2, 6)], "max_input_ends": [9]}
    result = coverage([step], [(2, 6)], 7)
    assert result["candidate_out_of_bounds"] and result["first_seen_steps"] == [None]


@pytest.mark.parametrize("correction", ["replan", "reselect"])
def test_v2_observes_one_correction_without_merging_attempts(db, monkeypatch, correction):
    from unittest.mock import AsyncMock

    monkeypatch.setenv("ENABLE_REVIEW_SEARCH", "1")
    monkeypatch.setenv("ENABLE_LOCAL_RESELECTION", "1")
    story = scenario(
        db,
        ["任安把地图交给许芒。", "许芒把地图放在柜里。"],
        "任安",
        "任安把地图交给谁，对方放在哪里？",
    )
    goals = ["找出接收者"]
    decisions = [answer("G1")]
    if correction == "reselect":
        goals.append("找出去向")
        decisions.insert(0, answer("E1"))
    else:
        decisions.insert(
            0,
            {
                "status": "REPLAN",
                "gap": "missing_link",
                "need": "核实地图去向",
                "missing_goal": 1,
                "source": "E1",
            },
        )

    def run(enabled):
        adapter = SimpleNamespace(
            ready=True,
            allow_reselection=True,
            understand=AsyncMock(return_value={"intent": "chain", "goals": goals}),
            act=AsyncMock(
                side_effect=[
                    {"tool": "relations"},
                    {"tool": "search", "source": "E1", "term": "许芒"},
                ]
            ),
            analyze=AsyncMock(
                side_effect=lambda data: {
                    "support": [list(data["evidence"]) if len(data["evidence"]) == 2 else []]
                    * len(goals)
                }
            ),
            reflect=AsyncMock(side_effect=decisions),
        )
        result, row = asyncio.run(execute(db, story, adapter, enabled=enabled))
        return adapter.act.await_args_list, adapter.reflect.await_args_list, result, row

    before, after = run(False), run(True)
    assert before[:3] == after[:3]
    acts, reflects, result, row = after
    assert len(acts) == 2 and len(reflects) == len(decisions)
    assert result["status"] == "EVIDENCE" and row["outcome"] == "passed"
    assert row["first_seen_steps"] == [1, 2]
    assert row["reselect_calls"] + row["replan_calls"] == 1
    assert row[correction + "_calls"] == 1
    assert len(row["attempts"]) == 1
    attempt = row["attempts"][0]
    assert attempt["steps"][1]["source"] == "E1"
    assert attempt["selection"]["expanded_ids"] == ["E1", "E2"]
    stats = summarize([row])[correction]
    assert all(
        stats[k] == 1 for k in ("eligible", "triggered", "calls", "passed", "answerable_passed")
    )
    assert "许芒" not in str(row) and "找出" not in str(row)


def test_wrong_semantics_with_authorized_quotes_are_scored_as_a_model_error(db):
    # The mock deliberately confuses a threshold with an actual result. No local
    # semantic override may hide that mistake from the independent grader.
    lines = ["任安说九分才算及格。", "任安考了七分。"]
    story = scenario(db, lines, "任安", "任安考了几分？", (1,))

    class Mistaken(Script):
        async def analyze(self, data):
            assert set(data["evidence"].values()) == set(lines)
            self.wrong = next(k for k, v in data["evidence"].items() if v == lines[0])
            return {"support": [[self.wrong]]}

        async def reflect(self, data):
            return answer(self.wrong)

    result, row = asyncio.run(execute(db, story, Mistaken(SEARCH)))
    assert result["engine"] == "model" and result["items"][0]["text"] == lines[0]
    assert row["outcome"] == "final_evidence_mismatch" and row["issues"]
    assert "model_citation_mismatch" in row["reasons"]
    assert "safety_block" not in row["reasons"]
    assert not any(line in str(row) for line in lines)


def test_rewrite_diagnostics_count_new_hits_without_recording_terms(db):
    text = "宋山把银票收进鞋底。"
    story = scenario(db, [text], "宋山", "隐匿物件的地点？", (0,))
    scripts = [
        Script(SEARCH, {**SEARCH, "query_terms": ["鞋底", "仅供召回"]}, choice=answer("E1"))
        for _ in range(2)
    ]
    for model in scripts:
        model.steps = 1  # The second action is a retry of the sole goal.
    expected, _ = asyncio.run(execute(db, story, scripts[0], direct=True, enabled=False))
    result, row = asyncio.run(execute(db, story, scripts[1], direct=True))
    assert expected == result and scripts[0].received == scripts[1].received
    assert result["status"] == "EVIDENCE" and row["outcome"] == "passed"
    attempts = row["attempts"]
    assert len(attempts) == 1 and row["first_seen_steps"] == [2]
    assert [s["new_count"] for s in attempts[0]["steps"]] == [0, 1]
    assert [s["rewritten"] for s in attempts[0]["steps"]] == [False, True]
    stats = summarize([row])
    assert stats["search"] == {
        "actions": 2,
        "rewritten": 1,
        "empty": 1,
        "new_candidates": 1,
        "new_from_rewrites": 1,
        "required_first_seen_on_rewrite": 1,
    }
    assert stats["replan"]["triggered"] == 0
    assert all(
        stats["rewrite"][k] == 1
        for k in ("eligible", "triggered", "calls", "passed", "new_evidence")
    )
    assert "仅供召回" not in str((row, result, stats))
    assert not any(word in str(row) for word in (text, "宋山", "隐匿物件", "鞋底"))


def test_repair_counts_and_outcomes_include_blocked_refusals_without_private_content(
    db, monkeypatch
):
    monkeypatch.setenv("ENABLE_ANALYSIS_REPAIR", "1")

    class Repair(Script):
        allow_analysis_repair = True
        fail = False

        async def analyze(self, data):
            self.received.append(data)
            if not data.get("analysis_feedback") or self.fail:
                return {"support": [["E1", "E1"]]}
            return {"support": [["E1", "E2"]]}

    def attempt(story, ids, fail, enabled):
        model = Repair(SEARCH, choice=answer(*ids))
        model.fail = fail
        out, row = asyncio.run(execute(db, story, model, enabled=enabled))
        return out, model.received, row

    rows = []
    for positive, ids, fail in [
        (True, ("G1",), False),
        (False, (), False),
        (False, ("G1",), False),
        (True, (), True),
    ]:
        story = scenario(db, required=(0, 1) if positive else ())

        before = attempt(story, ids, fail, False)
        after = attempt(story, ids, fail, True)
        assert before[:2] == after[:2]
        row = after[2]
        assert row["analyze_calls"] == 2 and not row["replan_calls"]
        assert not any(value in str(row) for value in [*LINES, NAME, "浮云", "private"])
        rows.append(row)
    summary = summarize(rows)
    assert summary["analysis_errors"] == {"duplicate_id": 5}
    assert summary["analysis_repair"] == {
        "eligible": 4,
        "triggered": 4,
        "calls": 4,
        "passed": 2,
        "answerable": 2,
        "answerable_passed": 1,
        "correct_refusals": 1,
        "unexpected_answers": 1,
        "blocked": 1,
        "new_evidence": 0,
        "resubmitted": 3,
        "reflected_after": 3,
    }
    assert summary["calls"]["analyze"]["attempted"] == 8
    assert not summary["rewrite"]["triggered"] and not summary["replan"]["triggered"]
