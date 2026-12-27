"""D5 scores immutable primary rows separately from rewrites, timing runs and legacy."""

import asyncio
import json
import os
from contextlib import closing
from copy import deepcopy

import pytest

from backend.storage import Store
from scripts import eval_memory as memory
from scripts.evidence_diagnostics import DiagnosticError


@pytest.fixture(scope="module")
def rules(tmp_path_factory):
    output = tmp_path_factory.mktemp("reports") / "memory.json"
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ENABLE_EVENT_MEMORY", "0")
        patch.setenv("AGENT_VERSION", "v2")
        patch.setattr(memory, "MeasuredModel", lambda: pytest.fail("rules must not probe"))
        code = memory.main(["--engine", "rules", "--output", str(output)])
        assert os.environ["ENABLE_EVENT_MEMORY"] == "0"
        assert output.exists() and code == 0
        return json.loads(output.read_text())


def test_migrated_checkpoints_and_timing_populations(rules):
    assert rules["engine"] == "rules" and rules["agent_version"] == "v2"
    assert rules["model_key"] is None
    assert set(rules["groups"]) == {"direct-off", "direct-on", "selected-off", "selected-on"}
    for name, group in rules["groups"].items():
        stats = group["summary"]
        assert (stats["total"], stats["answerable"], stats["refusals"]["total"]) == (19, 10, 9)
        assert group["warm"]["total"] == 95 and not group["changes_on_repeat"]
        assert group["first_per_story"]["n"] == 3
        assert group["indexing"]["rule_blocks"] > 0 and group["indexing"]["duplicates"] == 0
        assert stats["model_subset"] is None and not stats["model_dispatched"]
        assert not stats["unsafe"] and not stats["unsafe_candidates"]
        assert len(group["results"]) == 19 and len(rules["rewrites"][name]["results"]) == 4
        assert all(r["run_kind"] == "primary" for r in group["results"])
        enabled = name.endswith("-on")
        assert group["features"]["event_memory"] is enabled
        assert all(
            (row["selection_span"] is None) == name.startswith("direct") for row in group["results"]
        )
        if enabled:
            assert stats["passed"] == 19 and stats["complete"] == 10
            assert not stats["wrong_accepts"] and not stats["false_associations"]
            assert stats["events"]["outcomes"]["hit"] > 0
            assert stats["events"]["outcomes"]["conflict"] > 0
            assert stats["conflict_cases"]
            for category in ("story1", "story2", "story3"):
                assert any(
                    r["category"] == category
                    and r["required_spans"]
                    and not r["issues"]
                    and r["events"]
                    and r["complete_step"]
                    for r in group["results"]
                )
        else:
            assert stats["events"]["triggered"] == 0
    encoded = json.dumps(rules, ensure_ascii=False)
    for lines, checks in memory.STORIES + memory.REWRITES:
        assert not any(line in encoded for line in lines)
        assert not any(
            question in encoded or anchor in encoded for _, question, _, anchor in checks
        )


def test_selected_action_before_reveal_does_not_prove_real_identity(rules):
    for name in ("selected-off", "selected-on"):
        early = next(r for r in rules["groups"][name]["results"] if r["case_id"] == "story2-01")
        assert early["status"] == "INSUFFICIENT" and not early["final_spans"]
        assert early["outcome"] == "correct_refusal"


def test_memory_comparison_rejects_changed_inputs_and_mixed_paths(rules):
    for entry in ("direct", "selected"):
        off, on = (rules["groups"][entry + "-" + mode] for mode in ("off", "on"))
        diff = rules["comparisons"]["memory"][entry]
        assert diff["total"] == 19
        assert (
            len(diff["gains"]) - len(diff["regressions"])
            == on["summary"]["passed"] - off["summary"]["passed"]
        )
        other = deepcopy(on)
        other["results"].reverse()
        assert memory.compare(off, other) == diff
        other["results"][0]["cursor"] += 1
        with pytest.raises(DiagnosticError, match="checkpoints"):
            memory.compare(off, other)
        other["agent_version"] = "legacy"
        with pytest.raises(DiagnosticError, match="version"):
            memory.compare(off, other)


def test_legacy_comparison_is_separate(monkeypatch):
    monkeypatch.delenv("ENABLE_EVENT_MEMORY", raising=False)
    report = memory.evaluate("rules", "legacy", 0)
    assert "ENABLE_EVENT_MEMORY" not in os.environ
    assert not report["comparisons"] and set(report["groups"]) == {
        "direct-legacy",
        "selected-legacy",
    }
    for group in report["groups"].values():
        assert group["agent_version"] == "legacy" and group["warm"] is None
        assert group["summary"]["total"] == 19


class Controlled:
    ready = True

    def __init__(self):
        self.inputs = []
        self.offers = []

    async def understand(self, data):
        self.inputs.append(data)
        self.offers.append(tuple(data["tools"]))
        return {"intent": "search", "goals": ["查询原文"]}

    async def act(self, data):
        self.inputs.append(data)
        self.offers.append(tuple(data["tools"]))
        return {"tool": "memory" if "memory" in data["tools"] else "search"}

    async def analyze(self, data):
        self.inputs.append(data)
        return {"support": [list(data["evidence"])]}

    async def reflect(self, data):
        self.inputs.append(data)
        if not data["evidence"]:
            return {"status": "INSUFFICIENT"}
        return {
            "status": "EVIDENCE",
            "items": [{"id": eid, "kind": "QUOTE"} for eid in data["evidence"]],
        }


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_actual_offers_and_inputs_do_not_see_replaced_suffix(
    tmp_path, monkeypatch, direct, enabled
):
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", str(int(enabled)))
    results = []
    for i, suffix in enumerate(("藏在蓝纸后的密令。", "无关的结尾。")):
        model = Controlled()
        store = Store(tmp_path / str(i), "eval-rules")
        stories = [
            (
                ["游舟救下姜茵。", "沈墨的化名是游舟。", suffix],
                [(2, "沈墨救下了谁？", [1, 2], "沈墨")],
            )
        ]
        with closing(store.db):
            group = asyncio.run(
                memory.measure(
                    store,
                    engine="mock",
                    version="v2",
                    direct=direct,
                    model=model,
                    repeats=0,
                    stories=stories,
                )
            )
        row = group["results"][0]
        assert not row["model_completed"] and row["understand_calls"] == row["act_calls"] == 1
        assert row["model_ready"] and not row["fallback"]
        assert ("memory" in row["offered_tools"][0]) == enabled
        assert bool(row["events"]) == enabled
        assert not model.inputs[0]["anchor"] or model.inputs[0]["anchor"] == "沈墨"
        assert suffix not in str(model.inputs) and "story1-01" not in str(model.inputs)
        assert "沈墨" not in str(group)
        if enabled:
            assert row["status"] == "EVIDENCE" and row["final_spans"] == row["required_spans"]
            assert row["reflect_calls"] == 1
        steps = row["attempts"][0]["steps"]
        results.append(
            (
                model.inputs,
                row["final_spans"],
                [{k: v for k, v in step.items() if k != "ms"} for step in steps],
            )
        )
    assert results[0] == results[1]


def test_missing_sglang_service_never_publishes_model_score(monkeypatch, tmp_path):
    class Unavailable:
        ready = False

        async def probe(self):
            pass

        async def close(self):
            pass

    monkeypatch.setattr(memory, "MeasuredModel", Unavailable)
    monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")
    path = tmp_path / "missing.json"
    with pytest.raises(SystemExit) as exc:
        memory.main(["--engine", "sglang", "--output", str(path)])
    assert exc.value.code == 2 and not path.exists()
    assert os.environ["ENABLE_EVENT_MEMORY"] == "1"
