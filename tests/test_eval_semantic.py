"""Regression checks for the benchmark, independent of the reader's quality score."""

import asyncio
import json
from collections import Counter

import pytest

from scripts.eval_semantic import grade, load_suite, main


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
