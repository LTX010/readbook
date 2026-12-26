"""The novel stays outside the repository. Exercise the runner on a synthetic book."""

import asyncio
import sys

import pytest

from backend.storage import Store
from scripts.eval_doupo import Pair, evaluate, load_pairs, locate, main, outcome, summarize


@pytest.fixture
def sample():
    text = "第1章 进城\n\n　　工匠拿起铜铃。\n\n　　铜铃响了三次。\n"
    text += "".join(f"第{i}章 雨天\n下雨了。\n" for i in range(2, 101))
    text += "第101章 回乡\n他再次看见铜铃。"
    pair = Pair(
        id="sample",
        term="铜铃",
        category="事件",
        anchor="1.1",
        before="1.1",
        evidence=["1.2"],
        later="101.1",
        question="铜铃响了几次？",
        reference="三次",
    )
    return text, pair


def test_frozen_annotations_and_edition_guard(tmp_path, monkeypatch):
    pairs = load_pairs()
    assert len(pairs) == len({p.question for p in pairs}) == 50
    assert sum(bool(p.later) for p in pairs) == 32
    novel = tmp_path / "different.txt"
    novel.write_text("第1章 新版", encoding="utf8")
    monkeypatch.setattr(sys, "argv", ["eval_doupo.py", str(novel)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_real_agent_uses_same_anchor_until_later_reselection(tmp_path, sample):
    text, pair = sample
    trials = locate(text, [pair])
    early, visible, later = trials
    assert early.selection == visible.selection != later.selection
    assert "三次" not in text[: early.cursor]
    assert text[slice(*visible.expected[0])] == "铜铃响了三次。"
    assert visible.expected == later.expected
    store = Store(tmp_path, "eval-rules")
    try:
        rows = asyncio.run(evaluate(store, text, trials))
    finally:
        store.db.close()
    assert [r["outcome"] for r in rows] == ["correct_refusal", "exact", "exact"]
    assert rows[1]["diagnostic"] == "in_pool"
    summary = summarize(rows)
    assert summary["correct_refusal_then_exact"]["count"] == 1
    assert summary["later"]["candidate_coverage"]["percent"] == 100


@pytest.mark.parametrize("change", [{"before": "1.2"}, {"anchor": "101.1"}, {"later": "99.1"}])
def test_invalid_progress_is_rejected(sample, change):
    text, pair = sample
    with pytest.raises(ValueError):
        locate(text, [pair.model_copy(update=change)])


def test_wrong_evidence_does_not_count_as_refusal(sample):
    text, pair = sample
    before, after, later = locate(text, [pair])
    a, b = after.expected[0]
    empty = {"status": "INSUFFICIENT", "items": []}
    wrong = {"status": "RAW_ONLY", "items": [{"start": 1, "end": 3}]}
    extra = {"status": "RAW_ONLY", "items": [*wrong["items"], {"start": a, "end": b}]}
    assert outcome(after, extra) == "extra_evidence"
    rows = [
        {"id": pair.id, "phase": trial.phase, "actual": reply, "outcome": outcome(trial, reply)}
        for trial, reply in [(before, wrong), (after, wrong), (later, empty)]
    ]
    summary = summarize(rows)
    assert summary["before"]["false_answer"]["count"] == 1
    assert summary["after"]["false_refusal"]["count"] == 0
    assert summary["after"]["missing_evidence"]["count"] == 1
    assert summary["later"]["false_refusal"]["count"] == 1
    assert summary["primary_answers_missing_support"]["total"] == 2


def test_candidate_coverage_separates_search_from_routing_and_final_selection():
    rows = []
    for phase in ("before", "after", "later"):
        for i, diagnostic in enumerate(["in_pool", "retrieval", "segment", "relations"]):
            rows.append(
                {
                    "id": str(i),
                    "phase": phase,
                    "diagnostic": None if phase == "before" else diagnostic,
                    "outcome": "correct_refusal" if phase == "before" else "false_refusal",
                    "actual": {"items": []},
                }
            )
    later = summarize(rows)["later"]
    assert later["candidate_coverage"] == {"count": 1, "total": 4, "percent": 25}
    assert later["search_coverage"]["total"] == 3
    assert later["exact"]["count"] == 0


def test_direct_runner_scores_same_read_points_without_replaying_selection(
    tmp_path, sample, monkeypatch
):
    text, pair = sample
    trials = locate(text, [pair])
    from scripts.eval_doupo import RecallAgent

    original = RecallAgent.run

    async def record(self, key, revision, selection, question):
        assert selection is None
        return await original(self, key, revision, selection, question)

    monkeypatch.setattr(RecallAgent, "run", record)
    store = Store(tmp_path, "eval-rules")
    try:
        rows = asyncio.run(evaluate(store, text, trials, direct=True))
    finally:
        store.db.close()
    assert [r["outcome"] for r in rows] == ["correct_refusal", "exact", "exact"]
    assert all(r["selection"] is None and r["diagnostic"] is None for r in rows)
    assert rows[0]["coverage"] is None
    assert summarize(rows)["direct_recall"] == {"total": 2, "first": 2, "final": 2}
