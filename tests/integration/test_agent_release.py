"""End-to-end release checks must not promote local regressions to model evidence."""

import json

import pytest

from scripts import release_scenarios as checks


def test_queue_committed_before_independent_fact_read():
    result = checks.scenario("v2", "silver", "rules")
    assert result["passed"] and result["visible_facts"] >= 1


@pytest.mark.parametrize("version", ["legacy", "v2"])
def test_automatic_read_with_pending_analysis_restart_and_delete(version, monkeypatch):
    monkeypatch.setenv("ENABLE_INFERENCE", "external")
    result = checks.reader_cycle(version, "rules")
    assert result["passed"]
    assert [s["cursor"] for s in result["states"]] == [19, 19, 46, 19, 19, 46]
    for stage in result["states"]:
        assert [a["entry"] for a in stage["entries"]] == ["direct", "selected"]
        assert all(a["engine"] == "rules" and not a["attempts"] for a in stage["entries"])


def test_missing_service_never_substitutes_rule_scores(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, "deployment_probe", lambda: None)
    report = checks.release(tmp_path)
    assert report["decision"] == "hold" and report["model_ready"] is False
    assert "model_unavailable" in report["blockers"] and not report["runs"]


def test_missing_review_case_and_rules_force_hold(tmp_path, monkeypatch):
    calls = []

    def record(version, *args, **kwargs):
        calls.append(version)
        return {"passed": True}

    monkeypatch.setattr(checks, "reader_cycle", record)
    monkeypatch.setattr(checks, "scenario", record)
    report = checks.release(tmp_path, tmp_path, engine="rules")
    assert set(calls) == {"legacy", "v2"}
    assert {"rules_only", "holdout_unverified", "model_extraction_unverified"} <= set(
        report["blockers"]
    )
    assert report["model_ready"] is None and report["decision"] == "hold"


def test_holdout_requires_two_valid_chapters_and_a_missing_link(tmp_path):
    story = "第一章 晨雾\n陈晓把信交给冯雁。\n第二章 晚霞\n冯雁把信交给小安。"
    second = story.index("冯雁把")
    spec = {
        "full": len(story),
        "early": second,
        "selection": [7, 9],
        "question": "陈晓把信交给谁，对方又交给了谁？",
        "evidence": [[7, story.index("。") + 1], [second, len(story)]],
    }
    (tmp_path / "story.txt").write_text(story, encoding="utf8")

    def load():
        (tmp_path / "case.json").write_text(json.dumps(spec), encoding="utf8")
        return checks.holdout(tmp_path)

    text, (full, early) = load()
    assert text.decode() == story and full["evidence"] and not early["evidence"]
    spec["early"] += 1
    with pytest.raises(ValueError):
        load()
    spec["early"] = second
    spec["selection"] = [second, second + 2]
    with pytest.raises(ValueError):
        load()
