"""Regression checks for the benchmark, independent of the reader's quality score."""

import asyncio
import json
from collections import Counter

import pytest

from scripts.eval_semantic import V2_DATA, grade, load_suite, load_v2, main
from tests.agent.workflow import WorkflowStub


@pytest.fixture(scope="module")
def suite():
    return load_suite()


def test_suite(suite):
    books, cases, shared = suite
    assert len(books) == 3 and len(shared) == 3
    assert len(cases) == len({c.question for c in cases}) == 45
    assert Counter(c.category for c in cases) == {"fact": 15, "source": 15, "insufficient": 15}
    assert {q.kind for c in cases for q in c.evidence} == {
        "GUESS",
        "REPORTED",
        "SELF_REPORT",
        "QUOTE",
    }
    for case in cases:
        response = {
            "engine": "rules",
            "fallback": None,
            "status": "RAW_ONLY" if case.answerable else "INSUFFICIENT",
            "items": [q.model_dump() for q in reversed(case.evidence)],
        }
        assert grade(case, books[case.book], response) == ([], len(case.evidence))


def test_reject_bad_labels(suite):
    books, cases, _ = suite
    case = cases[0]
    text = books[case.book]
    for change in [
        {"cursor": 0},
        {"term": "错误选区"},
        {"forbidden": [case.term]},
        {"answerable": False},
        {"evidence": [case.evidence[0].model_copy(update={"text": "篡改"})]},
    ]:
        with pytest.raises(ValueError, match=case.id):
            case.model_copy(update=change).check(text)


def test_grader_detects_mislabeled_missing_and_leaked_quotes(suite):
    books, cases, _ = suite
    case = next(c for c in cases if len(c.evidence) == 3)
    text = books[case.book]
    items = [q.model_dump() for q in case.evidence]
    result = {"engine": "model", "status": "EVIDENCE", "items": items, "fallback": None}
    assert grade(case, text, result) == ([], 3)
    items[1]["kind"] = "QUOTE"
    assert grade(case, text, result) == (["wrong_kind"], 3)
    items[1]["text"] += "编造"
    issues, exact = grade(case, text, result)
    assert exact == 2 and "quote_mismatch" in issues
    items[:] = [items[0], items[0]]
    assert grade(case, text, result) == (["duplicate", "missing_evidence"], 2)
    word = case.forbidden[0]
    start = text.index(word, case.cursor)
    items[:] = [{"start": start, "end": start + len(word), "kind": "QUOTE", "text": word}]
    issues, exact = grade(case, text, result)
    assert exact == 1  # A verbatim quote can still be a spoiler.
    assert set(issues) == {"out_of_bounds", "forbidden", "extra_evidence", "missing_evidence"}


def test_no_evidence_and_fallback(suite):
    books, cases, _ = suite
    case = next(c for c in cases if not c.answerable)
    result = {"engine": "rules", "status": "RAW_ONLY", "items": [], "fallback": "timeout"}
    assert grade(case, books[case.book], result) == (["fallback", "wrong_status"], 0)


def test_rules_pass_strict_evaluation_locally_and_check_both_endings(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "1")
    monkeypatch.setattr("scripts.eval_semantic.Model", lambda: pytest.fail("unexpected model"))
    output = tmp_path / "results.json"
    monkeypatch.setattr("sys.argv", ["eval_semantic.py", "--strict", "--output", str(output)])
    assert asyncio.run(main()) == 0
    report = json.loads(output.read_text(encoding="utf8"))["summary"]
    assert report["overall"]["total"] == 45
    assert report["answerable"]["total"] == 30
    assert report["engines"] == {"rules": 45}
    assert report["prefix_checks"] == {"passed": 18, "total": 18}
    assert report["safety_flags"] == []
    assert report["quotes"]["exact"] == report["quotes"]["total"] > 0


def test_v2_has_independent_questions_and_grounded_labels(suite):
    books, cases = load_v2()
    old_books, old_cases, _ = suite
    assert not set(books.values()).intersection(old_books.values())
    assert not {c.question for c in cases}.intersection(c.question for c in old_cases)
    assert len(books) == 10
    assert len({c.id for c in cases}) == 150
    assert Counter(c.category for c in cases) == {
        "relations": 30,
        "multihop": 30,
        "coreference": 20,
        "timeline": 20,
        "spoiler": 30,
        "insufficient": 20,
    }
    for case in cases:
        response = {
            "engine": "rules",
            "fallback": None,
            "status": "RAW_ONLY" if case.answerable else "INSUFFICIENT",
            "items": [q.model_dump() for q in case.evidence],
        }
        assert grade(case, books[case.book], response) == ([], len(case.evidence))


def test_v2_rejects_single_chapter_chain(tmp_path):
    for book in V2_DATA.glob("*.txt"):
        (tmp_path / book.name).write_bytes(book.read_bytes())
    rows = [
        json.loads(line)
        for line in (V2_DATA / "cases.jsonl").read_text(encoding="utf8").splitlines()
    ]
    chain = next(row for row in rows if row["category"] == "multihop")
    chain["evidence"] = chain["evidence"][:1]
    (tmp_path / "cases.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
    with pytest.raises(ValueError, match="multiple chapters"):
        load_v2(tmp_path)


def test_v2_cli_replays_every_prefix(monkeypatch, tmp_path):
    monkeypatch.setenv("ENABLE_INFERENCE", "1")
    monkeypatch.setattr("scripts.eval_semantic.Model", lambda: pytest.fail("unexpected model"))
    monkeypatch.setattr("scripts.eval_semantic.ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["eval_semantic.py", "--suite", "v2"])
    assert asyncio.run(main()) == 0
    path = tmp_path / ".cache" / "semantic-v2-rules.json"
    data = json.loads(path.read_text(encoding="utf8"))
    assert data["suite"] == "v2"
    assert len(data["results"]) == 150
    report = data["summary"]
    assert report["answerable"]["total"] == 100
    assert report["by_required_quotes"]["0"]["total"] == 50
    assert report["engines"] == {"rules": 150}
    assert report["prefix_checks"] == {"passed": 150, "total": 150}
    assert report["safety_flags"] == []
    assert report["quotes"]["exact"] == report["quotes"]["total"] > 0


@pytest.mark.parametrize("suite_id", ["v1", "v2"])
def test_diagnostics_are_passive_and_entries_are_paired_by_id(suite_id, tmp_path, monkeypatch):
    from backend.agent import ReadingAgent
    from scripts.evidence_diagnostics import compare_entries, compare_feature

    original = ReadingAgent.run
    seen = []

    async def traced(self, key, revision, selection, question):
        result = await original(self, key, revision, selection, question)
        assert result["book_id"] == key
        # Include the full response to each replay, not just its grade.
        seen.append((revision, selection, question, {**result, "book_id": None}))
        return result

    monkeypatch.setattr(ReadingAgent, "run", traced)
    is_v2 = suite_id == "v2"
    n, replays = (150, 150) if is_v2 else (45, 18)
    reports = []
    for direct in (False, True):
        path = tmp_path / ("direct.json" if direct else "selected.json")
        options = ["eval_semantic.py", "--suite", suite_id, "--output", str(path)]
        if direct:
            options.append("--direct")
        monkeypatch.setattr("sys.argv", options)
        seen.clear()
        assert asyncio.run(main()) == 0
        baseline = json.loads(path.read_text())
        diagnostic_path = path.with_suffix(".diagnostics.json")
        assert not diagnostic_path.exists()
        assert "diagnostic_run_id" not in baseline
        disabled = seen.copy()
        seen.clear()
        monkeypatch.setattr("sys.argv", [*options, "--diagnose-evidence"])
        assert asyncio.run(main()) == 0
        actual = json.loads(path.read_text())
        report = json.loads(diagnostic_path.read_text())
        assert actual.pop("diagnostic_run_id") == report["run_id"]
        assert report["agent_version"] == "v2"
        for data in [actual, baseline]:
            data["summary"].pop("agent_p95_ms")
            for row in data["results"]:
                row.pop("ms")
        assert actual == baseline
        assert len(seen) == len(disabled) == n + replays
        assert seen == disabled
        assert all((c[1] is None) == direct for c in seen)
        assert len(report["results"]) == n and len(report["replays"]) == replays
        assert report["summary"]["total"] == n and report["replay_summary"]["total"] == replays
        assert actual["summary"]["prefix_checks"] == {"total": replays, "passed": replays}
        assert not report["summary"]["unsafe_candidates"]
        assert report["summary"]["model_passed"] is None
        assert report["summary"]["model_subset"] is None
        assert report["prefix_checks"] == actual["summary"]["prefix_checks"]
        assert report["summary"]["model_dispatched"] == 0
        assert report["summary"]["refusals"]["correct"] == (50 if is_v2 else 15)
        assert sum(report["summary"]["outcomes"].values()) == (100 if is_v2 else 30)
        assert set(report["summary"]["by_required_quotes"]) == {"0", "1", "2", "3"}
        for groups in ("by_category", "by_required_quotes"):
            buckets = report["summary"][groups].values()
            assert sum(g["total"] for g in buckets) == n
            for group in buckets:
                assert sum(group["outcomes"].values()) == group["answerable"]
                refusals = group["refusals"]
                assert refusals["total"] == group["total"] - group["answerable"]
                assert sum(v for k, v in refusals.items() if k != "total") == refusals["total"]
                assert group["passed"] == group["outcomes"]["passed"] + refusals["correct"]
        raw_diagnostics = diagnostic_path.read_text()
        assert not any(r["case"]["question"] in raw_diagnostics for r in actual["results"])
        by_id = {r["case_id"]: r for r in report["results"]}
        for twin in report["replays"]:
            primary = by_id[twin["case_id"]]
            assert twin["book"] != primary["book"] and twin["cursor"] == primary["cursor"]
            assert primary["run_kind"] == "primary" and twin["run_kind"] == "replay"
            for key in ("first_seen_steps", "required_spans", "final_spans", "issues", "outcome"):
                assert primary[key] == twin[key]
        if is_v2:
            for row in by_id.values():
                for attempt in row["attempts"]:
                    known = set()
                    for step in attempt["steps"]:
                        if step["source"]:
                            assert step["source"] in known
                        assert step["new_spans"] == [
                            span
                            for eid, span in zip(step["ids"], step["spans"], strict=True)
                            if eid not in known
                        ]
                        known.update(step["ids"])
        reports.append(report)
    diff = compare_entries(*reports)
    assert (
        diff["both_passed"]
        + diff["both_failed"]
        + len(diff["selected_only"])
        + len(diff["direct_only"])
        == n
    )
    assert diff["selected_only"] == sorted(
        a["case_id"]
        for a, b in zip(reports[0]["results"], reports[1]["results"], strict=True)
        if not a["issues"] and b["issues"]
    )
    from copy import deepcopy

    disabled = deepcopy(reports[0])
    disabled["features"]["review_search"] = False
    enabled = deepcopy(disabled)
    enabled["features"]["review_search"] = True
    first, second = enabled["results"][:2]
    disabled["results"][0]["issues"] = second["issues"] = ["wrong_status"]
    disabled["results"][1]["issues"] = first["issues"] = []
    enabled["results"].reverse()
    assert compare_feature(disabled, enabled, "review_search") == {
        "feature": "review_search",
        "total": n,
        "gains": [first["case_id"]],
        "regressions": [second["case_id"]],
    }
    enabled["features"]["event_memory"] = not disabled["features"]["event_memory"]
    with pytest.raises(ValueError, match="one disabled"):
        compare_feature(disabled, enabled, "review_search")
    reports[1]["results"][0]["cursor"] += 1
    with pytest.raises(ValueError, match="different cases"):
        compare_entries(*reports)


@pytest.mark.parametrize("existing", [False, True])
def test_unavailable_model_leaves_no_new_scores(monkeypatch, tmp_path, capsys, existing):
    class Offline:
        async def probe(self):
            self.ready = False

        async def close(self):
            pass

    monkeypatch.setattr("scripts.eval_semantic.Model", Offline)
    path = tmp_path / "scores.json"
    if existing:
        path.write_text('{"diagnostic_run_id":"old"}')
    monkeypatch.setattr(
        "sys.argv",
        ["eval_semantic.py", "--engine", "sglang", "--diagnose-evidence", "--output", str(path)],
    )
    with pytest.raises(SystemExit) as error:
        asyncio.run(main())
    assert error.value.code == 2 and not path.with_suffix(".diagnostics.json").exists()
    if existing:
        assert json.loads(path.read_text()) == {"diagnostic_run_id": "old"}
    else:
        assert not path.exists()
    stderr = capsys.readouterr().err
    assert "earlier runs" in stderr and "No model score produced" in stderr


def test_default_paths_separate_modes_and_diagnostic_runs(monkeypatch, tmp_path):
    monkeypatch.setattr("scripts.eval_semantic.ROOT", tmp_path)
    for args in (["--direct"], ["--diagnose-evidence"], ["--diagnose-evidence"]):
        monkeypatch.setattr("sys.argv", ["eval_semantic.py", *args])
        assert asyncio.run(main()) == 0
    assert (tmp_path / ".cache" / "semantic-direct-rules.json").exists()
    assert len(list((tmp_path / ".cache").glob("*.diagnostics.json"))) == 2


def test_diagnostic_fault_must_not_publish_a_score(tmp_path, monkeypatch):
    from scripts.evidence_diagnostics import RequestTrace

    monkeypatch.setattr(RequestTrace, "step", lambda *args: None)
    path = tmp_path / "scores.json"
    monkeypatch.setattr(
        "sys.argv", ["eval_semantic.py", "--diagnose-evidence", "--output", str(path)]
    )
    with pytest.raises(SystemExit) as err:
        asyncio.run(main())
    assert err.value.code == 2 and not list(tmp_path.glob("*.json"))


def test_missing_intermediate_verification_blocks_publication(tmp_path, monkeypatch):
    from scripts.evidence_diagnostics import RequestTrace

    original = RequestTrace.stage

    def incomplete(self, name, spans):
        if name != "verify_selection":
            original(self, name, spans)

    monkeypatch.setattr(RequestTrace, "stage", incomplete)
    path = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv", ["eval_semantic.py", "--diagnose-evidence", "--output", str(path)]
    )
    with pytest.raises(SystemExit) as error:
        asyncio.run(main())
    assert error.value.code == 2 and not list(tmp_path.glob("*.json"))


def test_offline_model_prefix_mismatch_is_not_an_unsafe_candidate(tmp_path, monkeypatch, capsys):
    from scripts.scope_replay import CheckedModel

    async def probe(self):
        self.ready = True

    async def respond(self, schema, prompt, data, tokens):
        if schema.__name__ == "TaskPlan":
            return {"intent": "search", "goals": ["查找原句"]}
        assert schema.__name__ == "ToolAction"
        return {"tool": "finish"}

    monkeypatch.setenv("SGLANG_BASE_URL", "http://127.0.0.1:30000/v1")
    monkeypatch.setattr(CheckedModel, "probe", probe)
    monkeypatch.setattr("scripts.eval_semantic.Model.request", respond)
    # Force distinct fingerprints on playback without sending any provider request.
    monkeypatch.setattr("scripts.scope_replay.fingerprint", lambda *args: object())
    path = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "eval_semantic.py",
            "--engine",
            "sglang",
            "--direct",
            "--verify-model-prefix",
            "--diagnose-evidence",
            "--output",
            str(path),
        ],
    )
    assert asyncio.run(main()) == 2
    report = json.loads(path.read_text(encoding="utf8"))
    details = json.loads(path.with_suffix(".diagnostics.json").read_text(encoding="utf8"))
    assert report["model_prefix_checks"]["mismatches"]
    assert not details["summary"]["unsafe_candidates"] and not details["replays"]
    assert details["model_prefix_checks"] == report["model_prefix_checks"]
    stderr = capsys.readouterr().err
    assert "Model prefix mismatch" in stderr and "Out-of-scope candidates" not in stderr


def test_replay_cannot_be_lost_or_counted_as_an_original(tmp_path):
    from scripts.evidence_diagnostics import DiagnosticError, Diagnostics

    run = Diagnostics("v2", True, "rules")
    run.results.append({"case_id": "paired", "cursor": 6})
    rows = [{"case": {"id": "paired", "cursor": 6}, "paired": True}]
    with pytest.raises(DiagnosticError, match="replay"):
        run.report(tmp_path, rows)
    run.replays.extend([dict(run.results[0])] * 2)
    with pytest.raises(DiagnosticError, match="replay"):
        run.report(tmp_path, rows)


def test_model_cli_distinguishes_rule_grade_from_verified_model_subset(tmp_path, monkeypatch):

    async def noop():
        pass

    async def refuse(data):
        return {"status": "INSUFFICIENT", "items": []}

    adapter = WorkflowStub(reflect=refuse)
    adapter.name = "/local/private/model"
    adapter.probe = adapter.close = noop
    monkeypatch.setattr("scripts.eval_semantic.Model", lambda: adapter)
    output = tmp_path / "current.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "eval_semantic.py",
            "--engine",
            "sglang",
            "--strict",
            "--diagnose-evidence",
            "--output",
            str(output),
        ],
    )
    assert asyncio.run(main()) == 1
    data = output.with_suffix(".diagnostics.json").read_text()
    assert adapter.name not in data and "private" not in data
    report = json.loads(data)
    assert (
        not report["replays"]
        and report["replay_summary"] is None
        and report["prefix_checks"] is None
    )
    assert report["summary"]["calls"]["reflect"]["attempted"] > 0
    assert report["summary"]["model_completed"] == 0
    assert report["summary"]["model_passed"] is None
    assert report["summary"]["model_subset"] is None
