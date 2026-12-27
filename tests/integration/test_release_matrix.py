"""Isolated matrix fixtures. All provider events here are synthetic, never release evidence."""

import asyncio
import json
from contextlib import closing

import pytest

from backend.reading_agent.observations import observer
from backend.storage import Store
from scripts import eval_semantic as benchmark
from scripts import evidence_diagnostics as diagnostics
from scripts.release_matrix import GROUPS, validate_matrix


class ProtocolFixture:
    ready = True

    @staticmethod
    def respond(payload):
        # An offline event stream for testing both sides of the validator.
        trace = observer.get()
        trace.dispatch()
        trace.response(True, 200)
        return payload

    async def plan(self, data):
        return self.respond({"tool": "finish" if data["observations"] else "search"})

    async def choose(self, data):
        if not data["evidence"]:
            return self.respond({"status": "INSUFFICIENT", "items": []})
        return self.respond({"status": "EVIDENCE", "items": [{"id": "E1", "kind": "QUOTE"}]})

    async def understand(self, data):
        return self.respond({"intent": "search", "goals": ["查找原句"]})

    async def act(self, data):
        return self.respond({"tool": "finish" if data["replan_source"] else "search"})

    async def analyze(self, data):
        return self.respond({"support": [list(data["evidence"])]})

    reflect = choose


@pytest.fixture(scope="module")
def matrix(tmp_path_factory):
    root = tmp_path_factory.mktemp("matrix")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MODEL_NAME", "/local/hidden/test-name")
        for env in diagnostics.DEPLOYMENT.values():
            patch.setenv(env, "hidden-deployment")
        # Pin the test candidate even during concurrent worktree edits.
        metadata = {
            suite: diagnostics.candidate_metadata(benchmark.ROOT, suite) for suite in ("v1", "v2")
        }
        patch.setattr(diagnostics, "candidate_metadata", lambda root, suite: metadata[suite])
        statuses = []
        for name, (version, suite, engine, entry) in GROUPS.items():
            patch.setenv("AGENT_VERSION", version)
            direct = entry == "direct"
            model = ProtocolFixture() if engine == "sglang" else None
            trace = diagnostics.Diagnostics(suite, direct, engine)
            store = Store(tmp_path_factory.mktemp("books"), "eval-rules")
            with closing(store.db):
                rows = asyncio.run(
                    benchmark.evaluate(store, model, suite=suite, direct=direct, diagnostics=trace)
                )
            report = {
                "suite": suite,
                "engine": engine,
                "direct": direct,
                "model": "/local/hidden/test-name" if model else None,
                "summary": benchmark.summarize(rows),
                "results": rows,
                "diagnostic_run_id": trace.run_id,
            }
            detail = trace.report(benchmark.ROOT, rows, report["model"])
            benchmark.write_report(root / f"{name}.json", report)
            benchmark.write_report(root / f"{name}.diagnostics.json", detail)
            code = int(bool(report["summary"]["fallbacks"]))
            statuses.append(f"{name}\t{code}\n")
        (root / "exit-codes.tsv").write_text("".join(statuses))
        yield root


def test_matrix_regrades_both_versions_and_entries(matrix):
    result = validate_matrix(matrix)
    assert set(result["groups"]) == set(GROUPS), " ".join(result["blockers"])
    assert len(result["comparisons"]["versions"]) == len(result["comparisons"]["entries"]) == 8
    for name, group in result["groups"].items():
        _, suite, engine, _ = GROUPS[name]
        assert group["overall"]["total"] == (45 if suite == "v1" else 150)
        if engine == "rules":
            assert group["prefix_checks"]["passed"] == (18 if suite == "v1" else 150)
            assert group["model_subset"] is None
        else:
            assert group["prefix_checks"] is None
            assert group["model_completed"] == group["model_subset"]["total"] > 0
            assert group["latency_ms"]["total"]["n"] == group["overall"]["total"]
    pair = result["comparisons"]["versions"]["v2-rules-selected"]
    assert pair["historical_passed"] == 106
    assert pair["legacy_delta"] == 0
    entry = result["comparisons"]["entries"]["legacy-v2-rules"]
    assert (
        sum(len(entry[k]) for k in ("both_passed", "both_failed", "selected_only", "direct_only"))
        == 150
    )
    assert entry["first_difference"]
    assert "v2-v2-sglang-direct:below_135_of_150" in result["blockers"]
    assert "v2-v2-sglang-selected:below_26_of_30_multihop" in result["blockers"]
    serialized = json.dumps(result, ensure_ascii=False)
    case = benchmark.load_suite()[1][0]
    assert all(
        secret not in serialized
        for secret in [case.question, case.evidence[0].text, "hidden", str(matrix)]
    )


def test_incomplete_or_invalid_manifest(tmp_path):
    missing = validate_matrix(tmp_path)
    assert len(missing["groups"]) == 0 and "missing_or_invalid_exit_codes" in missing["blockers"]
    (tmp_path / "exit-codes.tsv").write_text(
        "legacy-v1-rules-direct\t1\nlegacy-v1-rules-direct\t0\n"
        "legacy-v2-sglang-direct\t2\n/private/path\t0\n"
    )
    result = validate_matrix(tmp_path)
    assert "legacy-v1-rules-direct:duplicate_exit" in result["blockers"]
    assert "legacy-v1-rules-direct:exit_1" in result["blockers"]
    assert "legacy-v2-sglang-direct:exit_2" in result["blockers"]
    assert "v2-v2-rules-selected:missing_exit" in result["blockers"]
    assert "/private" not in str(result)


def test_tampered_pairs_are_blocked(matrix, tmp_path):
    defects = {}

    def corrupt(name, reason, edit, *, sidecar=True):
        defects[name] = reason
        for suffix in (".json", ".diagnostics.json"):
            path = name + suffix
            data = json.loads((matrix / path).read_text())
            if sidecar == (suffix == ".diagnostics.json"):
                edit(data)
            benchmark.write_report(tmp_path / path, data)

    corrupt("legacy-v1-rules-selected", "wrong_version", lambda d: d.update(agent_version="v2"))
    corrupt("legacy-v2-rules-selected", "wrong_dataset", lambda d: d.update(dataset="stale"))
    corrupt("legacy-v1-sglang-selected", "wrong_model", lambda d: d.update(model_key="unrelated"))
    corrupt(
        "legacy-v1-rules-direct",
        "wrong_summary",
        lambda d: d["summary"]["overall"].update(passed=45),
        sidecar=False,
    )
    corrupt("legacy-v2-rules-direct", "missing_or_duplicate_case", lambda d: d["replays"].pop())
    corrupt("v2-v1-rules-selected", "run_id_mismatch", lambda d: d.update(run_id="0" * 32))
    corrupt(
        "v2-v1-rules-direct",
        "wrong_grade",
        lambda d: next(r for r in d["results"] if r["issues"]).update(issues=[]),
        sidecar=False,
    )
    corrupt(
        "v2-v2-rules-direct",
        "changed_annotation",
        lambda d: d["results"][0]["case"].update(question="private"),
        sidecar=False,
    )
    corrupt("v2-v2-rules-selected", "wrong_commit", lambda d: d.update(commit="0" * 40))

    def clear_network(d):
        call = next(
            c for r in d["results"] for a in r["attempts"] for c in a["calls"] if c["accepted"]
        )
        call["network_response"] = False

    corrupt("v2-v1-sglang-direct", "unverified_model_response", clear_network)
    corrupt(
        "v2-v2-sglang-direct", "wrong_diagnostic_summary", lambda d: d["summary"].update(passed=150)
    )
    (tmp_path / "exit-codes.tsv").write_bytes((matrix / "exit-codes.tsv").read_bytes())
    (tmp_path / "extra.diagnostics.json").write_text("{}")
    (tmp_path / "legacy-v2-sglang-direct.diagnostics.json").write_text("{}")
    (tmp_path / "legacy-v2-sglang-direct.json").write_text('{"suite":1,"suite":2}')
    result = validate_matrix(tmp_path)
    assert "unexpected_matrix_report" in result["blockers"]
    assert "legacy-v2-sglang-direct:duplicate_json_key" in result["blockers"]
    for name, reason in defects.items():
        assert f"{name}:{reason}" in result["blockers"]
        assert name not in result["groups"]
    assert "private" not in str(result)


def test_mixed_deployment_features_and_duplicate_run_are_not_paired(matrix, tmp_path):
    names = [
        "legacy-v1-sglang-selected",
        "legacy-v1-sglang-direct",
        "legacy-v2-sglang-selected",
        "legacy-v2-sglang-direct",
        "v2-v1-sglang-selected",
        "v2-v2-sglang-selected",
    ]
    original = json.loads((matrix / f"{names[0]}.diagnostics.json").read_text())
    for name in names:
        report = json.loads((matrix / f"{name}.json").read_text())
        traces = json.loads((matrix / f"{name}.diagnostics.json").read_text())
        if name == names[1]:
            traces["deployment"]["hardware"] = None
        elif name == names[2]:
            traces["features"]["review_search"] = not original["features"]["review_search"]
        elif name == names[3]:
            report["diagnostic_run_id"] = traces["run_id"] = original["run_id"]
        elif name == names[4]:
            traces["deployment"]["quantization"] = "1" * 64
        elif name == names[5]:
            traces["budget"]["steps"] += 1
        benchmark.write_report(tmp_path / f"{name}.json", report)
        benchmark.write_report(tmp_path / f"{name}.diagnostics.json", traces)
    (tmp_path / "exit-codes.tsv").write_bytes((matrix / "exit-codes.tsv").read_bytes())
    result = validate_matrix(tmp_path)
    assert f"{names[1]}:unknown_hardware" in result["blockers"]
    assert f"{names[2]}:mixed_features" in result["blockers"]
    assert f"{names[3]}:duplicate_run_id" in result["blockers"]
    assert f"{names[4]}:wrong_deployment" in result["blockers"]
    assert f"{names[5]}:wrong_budget" in result["blockers"]
    assert not result["comparisons"]["entries"] and not result["comparisons"]["versions"]


def test_no_model_success_from_renamed_rules(matrix, tmp_path):
    from hashlib import sha256

    name = "legacy-v1-sglang-direct"
    rules = "legacy-v1-rules-direct"
    model = json.loads((matrix / f"{name}.json").read_text())["model"]
    report = json.loads((matrix / f"{rules}.json").read_text())
    detail = json.loads((matrix / f"{rules}.diagnostics.json").read_text())
    report.update(engine="sglang", model=model)
    for row in report["results"]:
        row["paired"] = False
    report["summary"] = benchmark.summarize(report["results"])
    detail.update(
        requested_engine="sglang",
        temperature=0,
        model_key=sha256(model.encode()).hexdigest(),
        deployment=diagnostics.deployment_metadata(),
        replays=[],
        replay_summary=None,
        prefix_checks=None,
    )
    benchmark.write_report(tmp_path / f"{name}.json", report)
    benchmark.write_report(tmp_path / f"{name}.diagnostics.json", detail)
    (tmp_path / "exit-codes.tsv").write_text(f"{name}\t0\n")
    result = validate_matrix(tmp_path)
    assert f"{name}:no_verified_planning_and_selection" in result["blockers"]
    assert result["groups"][name]["model_subset"] is None
    assert result["groups"][name]["model_skipped"] == 45
