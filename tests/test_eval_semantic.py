"""Regression checks for the benchmark, independent of the reader's quality score."""

import asyncio
import json
from collections import Counter

import pytest

from scripts.eval_semantic import V2_DATA, grade, load_suite, load_v2, main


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


def test_direct_runner_counts_only_answerable_cases_and_not_the_twin(tmp_path, monkeypatch):
    from scripts.eval_semantic import RecallAgent

    original = RecallAgent.run

    async def no_selection(self, key, revision, selection, question):
        assert selection is None
        return await original(self, key, revision, selection, question)

    monkeypatch.setattr(RecallAgent, "run", no_selection)
    output = tmp_path / "no-selection.json"
    monkeypatch.setattr("sys.argv", ["eval_semantic.py", "--direct", "--output", str(output)])
    assert asyncio.run(main()) == 0
    report = json.loads(output.read_text(encoding="utf8"))
    assert report["direct"]
    summary = report["summary"]
    assert summary["prefix_checks"] == {"passed": 18, "total": 18}
    stats = summary["direct_recall"]
    assert stats["total"] == summary["answerable"]["total"] == 30
    assert 0 < stats["first"] <= stats["final"] <= stats["total"]
    assert all(bool(row["coverage"]) == row["case"]["answerable"] for row in report["results"])
