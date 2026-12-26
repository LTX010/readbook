"""Deterministic checks for the optional RAG experiment. No downloads or API calls."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.inference import Answer
from backend.joins import alias_evidence
from backend.planning import Span
from backend.text import Snapshot, TextIndex
from scripts.eval_rag import ExperimentTools, compare, fuse, summarize
from scripts.eval_rag_selector import Selection, request
from scripts.eval_semantic import load_v2
from scripts.rag_vectors import VisibleVectors


def test_fuse_rewards_shared_spans_without_counting_duplicates():
    a, b, c = (1, 4), (5, 8), (9, 11)
    assert fuse([a, b], [c, b]) == [b, a, c]
    assert fuse([a, a, b], [c]) == [a, c, b]


def test_guarded_does_not_turn_an_empty_lookup_into_an_answer(monkeypatch):
    prefix = TextIndex("南边有座桥。\n晚船回港。", [0]).prefix(Snapshot("a", 1, 12))
    vectors = SimpleNamespace(rank=lambda *_: [(0, 6), (7, 12)])
    monkeypatch.setattr("backend.agent.plot_candidates", lambda *_: [])
    tools = ExperimentTools(prefix, None, None, arm="guarded", vectors=vectors)
    assert tools.search("谁借走铅笔？") == []
    tools.arm = "hybrid"
    assert tools.search("谁借走铅笔？", limit=1) == [(0, 6)]
    assert tools.search("谁借走铅笔？", budget=5) == [(7, 12)]
    assert tools.focus(Span(0, 2)).vectors is vectors


def test_alias_requires_bound_subject_before_semantic_hits():
    assert alias_evidence("", "这个名字是本人的笔名吗？", {(0, 4): "王云的笔名是叶山。"}) == []


def test_visible_vectors_replace_clipped_line_and_hide_rows_on_rewind():
    np = pytest.importorskip("numpy")
    batches = []

    def encode(texts):
        batches.append(texts)
        return np.ones((len(texts), 2), dtype="float32")

    vectors = VisibleVectors(SimpleNamespace(np=np, encode=encode))
    text = "早班船抵港。船上有人。\n另一个人上岸。"
    book = TextIndex(text, [0])
    early = book.prefix(Snapshot("a", 1, 6))
    assert vectors.rank(early, "", "船", 8) == [(0, 6)]
    assert batches[0] == ["早班船抵港。"]
    late = book.prefix(Snapshot("a", 2, len(text)))
    spans = vectors.rank(late, "", "船", 8)
    assert [text[a:b] for a, b in spans] == text.splitlines()
    rewind = book.prefix(Snapshot("a", 3, 6))
    assert vectors.rank(rewind, "", "船", 8) == [(0, 6)]
    other = TextIndex("风雨已停了。", [0]).prefix(Snapshot("b", 1, 6))
    assert vectors.rank(other, "", "雨", 8) == [(0, 6)]
    assert batches[-2] == ["风雨已停了。"]


def test_external_selector_cannot_run_on_local_novel():
    with pytest.raises(ValueError, match="No external"):
        asyncio.run(compare(None, None, None, None, None, selector=object()))


def test_external_selector_requires_unchanged_public_fixtures():
    books, cases = load_v2()
    Selection.check_dataset(books, cases)
    books["chess"] += "未公开的尾声。"
    with pytest.raises(ValueError, match="unmodified"):
        Selection.check_dataset(books, cases)


def test_paired_counts_do_not_hide_regressions_or_merge_reading_positions():
    rows = []
    for arm, before, after in [
        ("baseline", "correct_refusal", "false_refusal"),
        ("hybrid", "false_answer", "exact"),
    ]:
        for phase, outcome in [("before", before), ("after", after)]:
            rows.append(
                {
                    "id": "one",
                    "category": phase,
                    "arm": arm,
                    "direct": True,
                    "answerable": phase == "after",
                    "covered": outcome == "exact",
                    "outcome": outcome,
                }
            )
    score = summarize(rows)["direct-hybrid"]
    assert score["passed"] == score["wins"] == score["losses"] == 1
    assert score["categories"]["before"] == {"false_answer": 1}
    with pytest.raises(ValueError, match="paired"):
        summarize(rows[:-1])


def test_public_requests_enforce_cap_and_reuse_journal(tmp_path):
    calls = []

    async def choose(payload):
        calls.append(payload)
        return Answer(status="INSUFFICIENT", items=[])

    model = SimpleNamespace(name="fake", choose=choose)
    journal = tmp_path / "api.jsonl"
    with pytest.raises(ValueError, match="Too many"):
        asyncio.run(request(model, {i: {} for i in range(301)}, journal))
    inputs = {"q": {"question": "未公开问题"}, "p": {}}
    result = asyncio.run(request(model, inputs, journal))
    assert asyncio.run(request(model, inputs, journal)) == result
    assert len(calls) == 2
    with pytest.raises(ValueError, match="across revisions"):
        asyncio.run(request(model, {str(i): {} for i in range(299)}, journal))
    assert len(calls) == 2
    records = [json.loads(line) for line in journal.read_text(encoding="utf8").splitlines()]
    assert all("question" not in r for r in records)


def test_interrupted_request_is_not_rebilled(tmp_path):
    journal = tmp_path / "api.jsonl"
    journal.write_text(json.dumps({"model": "fake", "key": "q"}) + "\n", encoding="utf8")
    model = SimpleNamespace(name="fake")
    assert asyncio.run(request(model, {"q": {}}, journal)) == {"q": None}


def test_only_one_process_can_reserve_calls_in_the_same_journal(tmp_path):
    journal = tmp_path / "calls.jsonl"
    other = """
import asyncio, sys
from pathlib import Path
from types import SimpleNamespace
from scripts.eval_rag_selector import request

async def choose(data):
    raise AssertionError("The second process must not send a request")

try:
    asyncio.run(request(SimpleNamespace(name="fake", choose=choose),
                        {"new": {}}, Path(sys.argv[1])))
except RuntimeError as exc:
    assert "in use" in str(exc)
else:
    raise AssertionError("Expected the journal to be busy")
"""
    calls = []

    async def choose(payload):
        calls.append(payload)
        # The parent has logged both attempts, but has not received an answer.
        if len(calls) == 2:
            child = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-B", "-c", other, str(journal)],
                cwd=Path(__file__).resolve().parents[1],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
            assert child.returncode == 0, child.stderr
        return Answer(status="INSUFFICIENT", items=[])

    model = SimpleNamespace(name="fake", choose=choose)
    inputs = {"q": {"a": 1}, "p": {"b": 2}}
    result = asyncio.run(request(model, inputs, journal))
    assert asyncio.run(request(model, inputs, journal)) == result
    assert calls == list(inputs.values())
    rows = [json.loads(line) for line in journal.read_text(encoding="utf8").splitlines()]
    assert sorted(row["key"] for row in rows) == ["p", "p", "q", "q"]


def test_cancelled_batch_releases_the_journal_without_rebilling(tmp_path):
    journal = tmp_path / "api.jsonl"

    async def stop(_):
        raise asyncio.CancelledError

    model = SimpleNamespace(name="fake", choose=stop)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(request(model, {"charged": {}}, journal))
    assert asyncio.run(request(model, {"charged": {}}, journal)) == {"charged": None}
