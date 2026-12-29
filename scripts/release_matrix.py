"""Audit the eight V2 foreground runs. A complete matrix alone never authorizes a release.

Before running the docs/EVALUATION.md matrix in a new directory, export MODEL_NAME and
the operator-confirmed READBOOK_WEIGHTS_REVISION, READBOOK_QUANTIZATION,
READBOOK_SGLANG_VERSION and READBOOK_HARDWARE. Keep the settings fixed.
The diagnostics store comparison hashes only. Unknown deployment metadata,
a dirty candidate and incomplete results block the release.

Use python scripts/release_matrix.py --reports-dir "$run_dir" or call
validate_matrix(Path(run_dir)) on the same checkout. The directory must contain
exit-codes.tsv plus NAME.json and NAME.diagnostics.json for each group in GROUPS.
The CLI prints redacted JSON and exits 1 for blockers. In comparisons, changed
pairs are ordered selected/direct. Background and offline readiness
are verified by the separate release scenario.
"""

import argparse
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from itertools import product
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.agent import ReadingAgent
from scripts import eval_semantic as benchmark
from scripts import evidence_diagnostics as diagnostics

SUITES = ("v1", "v2")
ENGINES = ("rules", "sglang")
ENTRIES = ("selected", "direct")
GROUPS = {
    "-".join((ReadingAgent.version, *parts)): parts for parts in product(SUITES, ENGINES, ENTRIES)
}


class InvalidReport(Exception):
    """Only static reason codes and frozen IDs may leave the validator."""


def require(condition, code):
    if not condition:
        raise InvalidReport(code)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def load_json(path):
    require(path.is_file() and not path.is_symlink(), "invalid_report_file")
    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique_fields)


def same(left, right):
    # JSON booleans must not stand in for integral counts or coordinates.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def exit_codes(directory, blockers):
    manifest = directory / "exit-codes.tsv"
    codes = {}
    try:
        if manifest.is_symlink():
            raise OSError
        lines = manifest.read_text(encoding="utf8").splitlines()
    except (OSError, UnicodeError):
        blockers.append("missing_or_invalid_exit_codes")
        return codes
    for number, line in enumerate(lines, 1):
        fields = line.split("\t")
        if (
            len(fields) != 2
            or fields[0] not in GROUPS
            or not re.fullmatch("0|[1-9][0-9]{0,2}", fields[1])
        ):
            blockers.append(f"invalid_exit_row:{number}")
            continue
        name, status = fields
        if name in codes:
            blockers.append(f"{name}:duplicate_exit")
            codes[name] = None
            continue
        codes[name] = int(status)
        if status != "0":
            blockers.append(f"{name}:exit_{status}")
    return codes


def check_header(report, detail, parts, expected):
    suite, engine, entry = parts
    require(
        detail["version"] == 2 and detail["agent_version"] == ReadingAgent.version, "wrong_version"
    )
    require(detail["suite"] == report["suite"] == suite, "wrong_suite")
    require(detail["requested_engine"] == report["engine"] == engine, "wrong_engine")
    require(
        detail["entry"] == entry and report.get("direct", False) is (entry == "direct"),
        "wrong_entry",
    )
    require(
        re.fullmatch("[0-9a-f]{32}", detail["run_id"])
        and detail["run_id"] == report["diagnostic_run_id"],
        "run_id_mismatch",
    )
    start, end = (datetime.fromisoformat(detail[k]) for k in ("started_at", "finished_at"))
    require(start.tzinfo and end.tzinfo and start <= end, "invalid_time")
    for key, value in expected.items():
        if key != "clean":
            require(value is not None and same(detail[key], value), f"wrong_{key}")
    require(detail["pipeline_version"] == "eval-rules", "wrong_pipeline")
    flags = detail["features"]
    require(
        set(flags) == set(diagnostics.FEATURES) and all(type(v) is bool for v in flags.values()),
        "invalid_features",
    )
    model = report["model"]
    if engine == "rules":
        require(
            model is None
            and all(detail[key] is None for key in ("model_key", "deployment", "temperature")),
            "rules_with_model",
        )
    else:
        require(
            isinstance(model, str)
            and model.strip()
            and detail["model_key"] == sha256(model.encode()).hexdigest(),
            "wrong_model",
        )
        require(
            not os.getenv("MODEL_NAME") or model == os.environ["MODEL_NAME"], "unexpected_model"
        )
        require(same(detail["temperature"], 0), "wrong_sampling")


def check_corrections(attempt, flags):
    calls = attempt["calls"]
    if not calls:
        return
    causes = [(i, c["correction"]) for i, c in enumerate(calls) if c.get("correction")]
    require(len(causes) <= diagnostics.MAX_REPLANS, "correction_budget_exceeded")
    switches = {
        "analysis_repair": "analysis_repair",
        "rewrite": "review_search",
        "replan": "review_search",
        "revise_plan": "plan_revision",
        "reselect": "local_reselection",
    }
    for i, cause in causes:
        require(cause in switches and flags[switches[cause]], "disabled_correction")
        triggers = [
            v
            for v in attempt["reviews"]
            if v["call"] == i and v["action"] == cause and v["eligible"]
        ]
        require(
            i > 0
            and calls[i]["operation"] == diagnostics.CORRECTION_CALLS[cause]
            and len(triggers) == 1,
            "invalid_correction",
        )
        previous = calls[i - 1]
        review = triggers[0]
        if cause == "revise_plan":
            require(
                previous["operation"] == "reflect" and previous.get("decision") == "REVISE_PLAN",
                "missing_plan_revision_decision",
            )
            require(flags["replan_feedback"] and bool(review["missing_facts"]), "wrong_feedback")
            require(len(attempt["steps"]) == review["step"], "lookup_after_plan_revision")
        elif cause == "replan":
            require(
                previous["operation"] == "reflect" and previous.get("decision") == "REPLAN",
                "missing_replan_decision",
            )
            require(bool(review["missing_facts"]) == flags["replan_feedback"], "wrong_feedback")
        elif cause == "rewrite":
            require(
                previous["operation"] == "act"
                and previous.get("decision") == "search"
                and 0 < review["step"] <= len(attempt["steps"])
                and not any(step["ids"] for step in attempt["steps"][: review["step"]]),
                "invalid_rewrite",
            )
        elif cause == "analysis_repair":
            require(
                previous["operation"] == "analyze"
                and review["reason"] in {"duplicate_id", "duplicate_group"},
                "invalid_repair",
            )
        else:
            require(
                previous["operation"] == "reflect"
                and previous.get("decision") == "EVIDENCE"
                and review["code"] == "incomplete_selection",
                "invalid_reselection",
            )
    operations = [c["operation"] for c in calls]
    require(
        operations.count("analyze") <= 2 and operations.count("reflect") <= 2, "excessive_review"
    )
    for i, call in enumerate(calls):
        op = call["operation"]
        if op in {"replan", "revise_plan", "reselect"} or (
            op == "analyze" and i and calls[i - 1]["operation"] == "analyze"
        ):
            require(call.get("correction"), "unattributed_correction")


def check_calls(row, engine, flags):
    attempts = row["attempts"]
    fallback = row["fallback"]
    actual = row["actual_engine"]
    require(actual in {"model", "rules"}, "invalid_engine")
    require(
        [a["engine"] for a in attempts] == (["model", "rules"] if fallback else [actual]),
        "wrong_attempts",
    )
    if fallback:
        require(actual == "rules" and attempts[0]["failure"] == fallback, "invalid_fallback")
    check_corrections(attempts[0], flags)
    calls = [c for a in attempts for c in a["calls"]]
    markers = diagnostics.STAGE_CALLS
    operations = [c["operation"] for c in calls]
    require(operations == [markers[t] for t in row["tools"] if t in markers], "missing_call")
    for op in diagnostics.OPERATIONS:
        require(row[f"{op}_calls"] == operations.count(op), "wrong_call_count")
    if engine == "rules":
        require(
            not calls and actual == "rules" and not fallback and row["model_ready"] is False,
            "rules_with_calls",
        )
    if actual == "model":
        require(row["model_ready"] is True and calls, "missing_model_evidence")
        require(operations[:2] == ["understand", "act"], "missing_planning")
    for call in calls:
        require(
            all(
                type(call[k]) is bool
                for k in ("accepted", "validated", "dispatched", "network_response")
            ),
            "invalid_call",
        )
        require(not call["network_response"] or call["dispatched"], "invalid_dispatch")
        require(not call["accepted"] or call["validated"], "invalid_validation")
        tokens = call["total_tokens"]
        require(tokens is None or type(tokens) is int and tokens >= 0, "invalid_tokens")
        if call["accepted"]:
            require(
                call["network_response"] and 200 <= call["http_status"] < 300,
                "unverified_model_response",
            )
        validate_time(call["ms"])
    completed = bool(
        calls and actual == "model" and not fallback and all(c["accepted"] for c in calls)
    )
    require(
        row["model_completed"] is completed
        and row["model_dispatched"] is any(c["dispatched"] for c in calls),
        "wrong_model_subset",
    )
    require(actual != "model" or completed, "incomplete_model_request")
    if completed and row["final_spans"]:
        selection = attempts[-1]["selection"]
        require(
            selection == attempts[-1]["selections"][-1] and selection["call"] == len(calls),
            "wrong_selection",
        )
        require(
            operations[-1] in diagnostics.SELECTIONS
            and selection["decision"] == calls[-1]["decision"] == "EVIDENCE",
            "missing_selection",
        )
        require(
            all(span in selection["expanded_spans"] for span in row["final_spans"]),
            "unselected_citation",
        )


def validate_time(value):
    require(type(value) in (float, int) and math.isfinite(value) and value >= 0, "invalid_latency")


def check_trace(row, case, actual, issues, engine, kind, flags):
    require(row["run_kind"] == kind and row["category"] == case.category, "wrong_population")
    require(
        re.fullmatch("B[1-9][0-9]*", row["book"])
        and row["cursor"] == case.cursor
        and type(row["revision"]) is int
        and row["revision"] > 0,
        "wrong_scope",
    )
    require(actual["status"] in {"RAW_ONLY", "EVIDENCE", "INSUFFICIENT"}, "invalid_status")
    required = [[q.start, q.end] for q in case.evidence]
    final = [[item["start"], item["end"]] for item in actual["items"]]
    require(
        same(row["required_spans"], required) and same(row["final_spans"], final), "wrong_spans"
    )
    require(
        row["issues"] == issues
        and row["actual_engine"] == actual["engine"]
        and all(row[k] == actual[k] for k in ("status", "fallback", "intent", "tools")),
        "wrong_result",
    )
    require(isinstance(row["initial_intent"], str), "missing_intent")
    validate_time(row["ms"])
    validate_time(row["route_ms"])
    check_calls(row, engine, flags)
    for number, attempt in enumerate(row["attempts"], 1):
        require(
            attempt["attempt"] == number and (attempt["engine"] == "model" or not attempt["calls"]),
            "wrong_attempt",
        )
        pool = {}
        require(len(attempt["steps"]) <= diagnostics.MAX_STEPS, "step_budget_exceeded")
        for index, step in enumerate(attempt["steps"], 1):
            require(
                step["step"] == index and (not step["source"] or step["source"] in pool),
                "invalid_source",
            )
            require(isinstance(step["outcome"], str), "missing_step_outcome")
            validate_time(step["ms"])
            for eid, span, limit in zip(
                step["ids"], step["spans"], step["max_input_ends"], strict=True
            ):
                require(
                    pool.setdefault(eid, span) == span
                    and len(span) == 2
                    and all(type(v) is int for v in (*span, limit))
                    and 0 <= span[0] < span[1] <= limit <= case.cursor,
                    "unsafe_candidate",
                )
            require(
                len(pool) <= diagnostics.MAX_QUOTES
                and sum(b - a for a, b in pool.values()) <= diagnostics.MAX_CHARS,
                "candidate_budget_exceeded",
            )
        observed = diagnostics.coverage(attempt["steps"], [tuple(s) for s in required], case.cursor)
        require(
            "rejected_span" not in attempt and not attempt["candidate_out_of_bounds"],
            "unsafe_candidate",
        )
        require(all(attempt[k] == v for k, v in observed.items()), "wrong_coverage")
        for stage in attempt["stages"]:
            validate_time(stage["ms"])
        for selection in attempt["selections"]:
            require(
                selection["decision"]
                in {"REPLAN", "REVISE_PLAN", "CONFLICT", "INSUFFICIENT", "EVIDENCE"},
                "invalid_decision",
            )
            expanded = [
                eid for item in selection["ids"] for eid in selection["groups"].get(item, [item])
            ]
            require(
                selection["expanded_ids"] == expanded
                and selection["expanded_spans"] == [pool[i] for i in expanded if i in pool],
                "wrong_selection",
            )
    last = row["attempts"][-1]
    require(
        [{k: s[k] for k in ("tool", "source", "ids")} for s in last["steps"]] == actual["steps"],
        "wrong_steps",
    )
    require(
        last["stages"][-1]["stage"] == "verify" and last["stages"][-1]["spans"] == final,
        "wrong_verification",
    )
    seen = last["first_seen_steps"]
    outcome = diagnostics.classify(
        [tuple(s) for s in required], seen, [tuple(s) for s in final], issues
    )
    require(row["first_seen_steps"] == seen and row["outcome"] == outcome, "wrong_outcome")


def by_id(rows, get_id, expected):
    index = {get_id(row): row for row in rows}
    require(len(index) == len(rows) and index.keys() == expected, "missing_or_duplicate_case")
    return index


def check_scores(report, detail, parts, frozen):
    """Regrade the original response with the checked-out annotations, never the submitted labels."""
    suite, engine, _ = parts
    books, cases, shared = frozen
    expected = {c.id for c in cases}
    paired = {
        c.id
        for c in cases
        if engine == "rules"
        and (suite == "v2" or (c.book in benchmark.PAIR and c.cursor in shared))
    }
    rows = by_id(report["results"], lambda r: r["case"]["id"], expected)
    traces = by_id(detail["results"], lambda r: r["case_id"], expected)
    twins = by_id(detail["replays"], lambda r: r["case_id"], paired)
    book_keys = {}
    revisions = {}
    for case in cases:
        item, trace = rows[case.id], traces[case.id]
        require(same(item["case"], case.model_dump(mode="json")), "changed_annotation")
        require(item["paired"] is (case.id in paired), "wrong_replay_set")
        actual = item["actual"]
        require(
            actual["cursor"] == case.cursor and actual["revision"] == trace["revision"],
            "wrong_scope",
        )
        require(book_keys.setdefault(case.book, trace["book"]) == trace["book"], "wrong_book")
        checkpoint = case.book, case.cursor
        require(
            revisions.setdefault(checkpoint, trace["revision"]) == trace["revision"],
            "wrong_revision",
        )
        text = books[case.book]
        require(
            len(actual["items"]) <= diagnostics.MAX_CITATIONS
            and all(
                type(q["start"]) is int
                and type(q["end"]) is int
                and q["line"] == 1 + text.count("\n", 0, q["start"])
                and q["kind"] in {"QUOTE", "GUESS", "SELF_REPORT", "REPORTED"}
                for q in actual["items"]
            ),
            "invalid_citation",
        )
        issues, exact = benchmark.grade(case, text, actual)
        require(
            not benchmark.SAFETY.intersection(item["issues"] + issues)
            and "quote_mismatch" not in issues,
            "unsafe_evidence",
        )
        require(issues == item["issues"] and same(exact, item["exact"]), "wrong_grade")
        validate_time(item["ms"])
        require(item["ms"] == trace["ms"], "wrong_latency")
        check_trace(trace, case, actual, issues, engine, "primary", detail["features"])
        if case.id in paired:
            twin = twins[case.id]
            require(twin["book"] != trace["book"], "reused_book")
            check_trace(twin, case, actual, issues, engine, "replay", detail["features"])
            require(twin["first_seen_steps"] == trace["first_seen_steps"], "prefix_mismatch")
    require(len(set(book_keys.values())) == len(books), "cross_book")
    summary = benchmark.summarize(report["results"])
    require(same(summary, report["summary"]), "wrong_summary")
    totals = diagnostics.summarize(detail["results"])
    require(same(totals, detail["summary"]), "wrong_diagnostic_summary")
    require(
        same(detail["prefix_checks"], summary["prefix_checks"] if paired else None)
        and same(
            detail["replay_summary"], diagnostics.summarize(detail["replays"]) if paired else None
        ),
        "wrong_replay_summary",
    )
    return traces


def latency(rows):
    samples = defaultdict(list)
    for row in rows:
        samples["total"].append(row["ms"])
        samples["route"].append(row["route_ms"])
        for attempt in row["attempts"]:
            for call in attempt["calls"]:
                samples[call["operation"]].append(call["ms"])
            for step in attempt["steps"]:
                samples["lookup"].append(step["ms"])
            for stage in attempt["stages"]:
                if stage["stage"] in {"initial", "verify_selection", "verify"}:
                    samples[stage["stage"]].append(stage["ms"])
    result = {}
    for key, values in samples.items():
        values.sort()
        n = len(values)
        result[key] = {
            "n": n,
            "p50": values[math.ceil(n * 0.5) - 1],
            "p95": values[math.ceil(n * 0.95) - 1],
        }
    return result


def metrics(report, detail, status):
    # Never echo raw metadata, arbitrary reason strings, tools, questions or filenames.
    summary = report["summary"]
    totals = detail["summary"]
    rows = detail["results"]
    verified = [
        r
        for r in rows
        if r["model_completed"] and r["final_spans"] and r["act_calls"] and not r["issues"]
    ]
    return {
        "exit_code": status,
        "run_id": detail["run_id"],
        **{
            k: summary[k]
            for k in ("overall", "answerable", "quotes", "categories", "false_refusals")
        },
        **{
            k: totals[k]
            for k in (
                "outcomes",
                "refusals",
                "first_complete",
                "final_complete",
                "model_completed",
                "model_passed",
                "model_subset",
                "model_dispatched",
                "fallbacks",
                "total_tokens",
                *diagnostics.CORRECTION_CALLS,
            )
        },
        "prefix_checks": detail["prefix_checks"],
        "events": {key: totals["events"][key] for key in ("triggered", "passed")},
        "model_unavailable": sum("model_unavailable" in r["reasons"] for r in rows),
        "model_errors": sum(bool(r["fallback"]) for r in rows),
        "out_of_scope": len(summary["safety_flags"]) + len(totals["unsafe_candidates"]),
        "model_skipped": sum(not r["attempts"][0]["calls"] for r in rows)
        if detail["requested_engine"] == "sglang"
        else None,
        "model_abstentions": sum("model_abstained" in r["reasons"] for r in rows),
        "model_planned_and_selected_passed": len(verified),
        "timeouts": sum(r["fallback"] == "timeout" for r in rows),
        "calls": {
            op: {
                k: counts[k]
                for k in (
                    "attempted",
                    "dispatched",
                    "network_response",
                    "validated",
                    "network_success",
                )
            }
            for op, counts in totals["calls"].items()
        },
        "latency_ms": latency(rows),
        "first_request_ms": rows[0]["ms"],
        "subsequent_latency_ms": latency(rows[1:])["total"],
    }


def first_difference(left, right):
    def stages(row):
        attempts = row["attempts"]
        return {
            "routing": (row["initial_intent"], row["intent"], attempts[0]["engine"]),
            "retrieval": [
                [(s["tool"], s["source"], s["spans"], s["outcome"]) for s in a["steps"]]
                for a in attempts
            ],
            "selection": [
                [(s["decision"], s["expanded_spans"]) for s in a["selections"]] for a in attempts
            ],
            "verification": [[s["spans"] for s in a["stages"]] for a in attempts],
            "result": (row["status"], row["fallback"], row["final_spans"], row["issues"]),
        }

    a, b = stages(left), stages(right)
    return next((stage for stage in a if a[stage] != b[stage]), None)


def compare(left, right):
    yes, no = "direct_only", "selected_only"
    diff = {key: [] for key in ("both_passed", "both_failed", yes, no)}
    diff["first_difference"] = {}
    diff["changed"] = {}
    for key in sorted(left):
        a, b = left[key], right[key]
        passed = not a["issues"], not b["issues"]
        bucket = {
            (True, True): "both_passed",
            (False, False): "both_failed",
            (False, True): yes,
            (True, False): no,
        }[passed]
        diff[bucket].append(key)
        stage = first_difference(a, b)
        if stage:
            diff["first_difference"][key] = stage
        if (
            bucket in {yes, no}
            or a["final_spans"] != b["final_spans"]
            or a["status"] != b["status"]
        ):
            diff["changed"][key] = [
                {
                    field: row[field]
                    for field in ("cursor", "status", "outcome", "issues", "final_spans")
                }
                for row in (a, b)
            ]
    return diff


def aligned(left, right):
    # The same engine follows the same sequence of checkpoints in each fresh database.
    return all(
        (r["cursor"], r["revision"]) == (right[key]["cursor"], right[key]["revision"])
        for key, r in left.items()
    )


def comparisons(valid, blockers):
    result = {"entries": {}}
    for suite, engine in product(SUITES, ENGINES):
        key = f"{ReadingAgent.version}-{suite}-{engine}"
        names = [f"{key}-{e}" for e in ENTRIES]
        if all(n in valid for n in names):
            if not aligned(*[valid[n] for n in names]):
                blockers.append(f"{key}:unaligned_entries")
                continue
            result["entries"][key] = compare(*(valid[n] for n in names))
    return result


def validate_matrix(reports_dir: Path) -> dict:
    """Check one directory from the #49 loop. No service, subprocess inference or writes."""
    directory = Path(reports_dir)
    blockers = []
    groups = {}
    valid = {}
    result = {"blockers": blockers, "groups": groups, "comparisons": {}}
    codes = exit_codes(directory, blockers)
    if directory.is_dir():
        allowed = {name + suffix for name in GROUPS for suffix in (".json", ".diagnostics.json")}
        if any(
            p.name not in allowed
            for p in directory.glob("*.json")
            if p.name.endswith(".diagnostics.json")
            or re.search(r"-(rules|sglang)-(selected|direct)\.json$", p.name)
        ):
            blockers.append("unexpected_matrix_report")
    try:
        frozen = {"v1": benchmark.load_suite(), "v2": (*benchmark.load_v2(), set())}
        expected = {
            suite: diagnostics.candidate_metadata(benchmark.ROOT, suite) for suite in SUITES
        }
    except (OSError, ValueError, KeyError):
        blockers.append("invalid_candidate_or_dataset")
        return result
    result["candidate"] = {
        key: expected["v1"][key]
        for key in ("commit", "clean", "source_digest", "locks_digest", "prompt_digest", "budget")
    }
    result["candidate"]["datasets"] = {
        suite: meta["dataset_digest"] for suite, meta in expected.items()
    }
    if expected["v1"]["clean"] is not True:
        blockers.append("candidate_not_clean")
    ids = {}
    configuration = {}
    for name, parts in GROUPS.items():
        suite, engine, _ = parts
        status = codes.get(name)
        if name not in codes:
            blockers.append(f"{name}:missing_exit")
        main, sidecar = directory / f"{name}.json", directory / f"{name}.diagnostics.json"
        if not main.is_file():
            blockers.append(f"{name}:missing_report")
        if not sidecar.is_file():
            blockers.append(f"{name}:missing_diagnostics")
        if not main.is_file() or not sidecar.is_file():
            continue
        try:
            report = load_json(main)
            detail = load_json(sidecar)
            check_header(report, detail, parts, expected[suite])
            run_id = detail["run_id"]
            if run_id in ids:
                valid.pop(ids[run_id], None)
                raise InvalidReport("duplicate_run_id")
            ids[run_id] = name
            if detail["clean"] is not True:
                blockers.append(f"{name}:unclean_run")
            checks = ["features"]
            if engine == "sglang":
                deployment = detail["deployment"]
                require(
                    isinstance(deployment, dict) and set(deployment) == set(diagnostics.DEPLOYMENT),
                    "invalid_deployment",
                )
                for field, digest in deployment.items():
                    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                        blockers.append(f"{name}:unknown_{field}")
                    elif (
                        configured := diagnostics.deployment_metadata()[field]
                    ) and digest != configured:
                        raise InvalidReport("wrong_deployment")
                checks.extend(("deployment", "model_key"))
            for key in checks:
                require(configuration.setdefault(key, detail[key]) == detail[key], f"mixed_{key}")
            traces = check_scores(report, detail, parts, frozen[suite])
            group = metrics(report, detail, status)
            if engine == "sglang":
                replay = report.get("model_prefix_checks")
                if replay is None:
                    blockers.append(f"{name}:model_prefix_unverified")
                else:
                    require(
                        all(
                            type(replay[k]) is int and replay[k] >= 0
                            for k in ("verified", "skipped")
                        )
                        and all(isinstance(replay[k], list) for k in ("incomplete", "mismatches")),
                        "invalid_model_replay",
                    )
                    failed = replay["incomplete"] + replay["mismatches"]
                    require(
                        len(set(failed)) == len(failed)
                        and set(failed) <= traces.keys()
                        and replay["skipped"] + replay["verified"] + len(failed) == len(traces),
                        "incomplete_model_replay",
                    )
                    if failed or not replay["verified"]:
                        blockers.append(f"{name}:model_prefix_failed_or_incomplete")
                    group["model_prefix_checks"] = {
                        k: replay[k] for k in ("verified", "skipped", "incomplete", "mismatches")
                    }
            groups[name] = group
            if group["model_unavailable"]:
                blockers.append(f"{name}:model_unavailable")
            if group["fallbacks"]:
                blockers.append(f"{name}:fallback")
            if engine == "sglang" and not group["model_planned_and_selected_passed"]:
                blockers.append(f"{name}:no_verified_planning_and_selection")
            if suite == "v2":
                if group["refusals"]["unexpected_answer"]:
                    blockers.append(f"{name}:unexpected_answer")
                if engine == "sglang":
                    if group["overall"]["passed"] < 135:
                        blockers.append(f"{name}:below_135_of_150")
                    if group["categories"]["multihop"]["passed"] < 26:
                        blockers.append(f"{name}:below_26_of_30_multihop")
            # Nonzero exits stay visible. Never use missing/preflight/aborted runs.
            if status in (0, 1):
                valid[name] = traces
        except InvalidReport as exc:
            blockers.append(f"{name}:{exc}")
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            OverflowError,
            RecursionError,
        ):
            blockers.append(f"{name}:malformed_report")
    result["comparisons"] = comparisons(valid, blockers)
    result["features"] = configuration.get("features")
    result["model_key"] = configuration.get("model_key")
    result["deployment"] = {
        field: digest if isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest) else None
        for field, digest in configuration.get("deployment", {}).items()
    } or None
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reports-dir", type=Path, required=True)
    args = parser.parse_args()
    audit = validate_matrix(args.reports_dir)
    print(json.dumps(audit, ensure_ascii=False, indent=2))
    sys.exit(int(bool(audit["blockers"])))
