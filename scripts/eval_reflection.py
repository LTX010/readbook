"""Run V2 with and without evidence review in isolated processes. Emit counts and IDs only."""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

EVALUATOR = Path(__file__).with_name("eval_semantic.py")


def run_v2(engine, enabled):
    # Each run gets a fresh index, queue, model client and the same V2 fixtures.
    with TemporaryDirectory() as folder:
        output = Path(folder) / "v2.json"
        result = subprocess.run(
            [
                sys.executable,
                str(EVALUATOR),
                "--suite",
                "v2",
                "--engine",
                engine,
                "--output",
                str(output),
            ],
            env={**os.environ, "ENABLE_EVIDENCE_REFLECTION": str(int(enabled))},
            check=False,
            stdout=subprocess.DEVNULL,
        )
        if not output.exists():
            raise SystemExit(result.returncode or 1)
        report = json.loads(output.read_text(encoding="utf8"))
        return report, result.returncode


def calls(rows):
    tools = Counter(tool for row in rows for tool in row["actual"]["tools"])
    return {
        "lookup_steps": sum(len(r["actual"]["steps"]) for r in rows),
        "plan_calls": tools["plan"],
        "select_calls": tools["select"],
        "total_ms": round(sum(r["ms"] for r in rows), 3),
    }


def metrics(report):
    rows = report["results"]
    result = {
        "passed": report["summary"]["overall"]["passed"],
        "false_answers": sum(
            not r["case"]["answerable"] and bool(r["actual"]["items"]) for r in rows
        ),
        "out_of_bounds": sum("out_of_bounds" in r["issues"] for r in rows),
        "prefix_checks": report["summary"]["prefix_checks"],
        **calls(rows),
        "p95_ms": report["summary"]["agent_p95_ms"],
    }
    for action in ("search", "reselect"):
        triggered = [
            r
            for r in rows
            if any(event["action"] == action for event in r["actual"].get("reflection", []))
        ]
        result[action] = {
            "triggered": len(triggered),
            "passed": sum(not r["issues"] for r in triggered),
            "case_ids": [r["case"]["id"] for r in triggered],
            **calls(triggered),
        }
    return result


def compare(before, after):
    if before["model"] != after["model"] or before["engine"] != after["engine"]:
        raise ValueError("Cannot compare different engines or models")
    pairs = list(zip(before["results"], after["results"], strict=True))
    if any(a["case"] != b["case"] for a, b in pairs):
        raise ValueError("Cannot compare different cases or reading scopes")
    result = {
        "engine": after["engine"],
        "off": metrics(before),
        "on": metrics(after),
        "new_passes": [b["case"]["id"] for a, b in pairs if a["issues"] and not b["issues"]],
        "regressions": [b["case"]["id"] for a, b in pairs if not a["issues"] and b["issues"]],
    }
    for action in ("search", "reselect"):
        group = result["on"][action]
        for key in ("new_passes", "regressions"):
            group[key] = [case for case in group["case_ids"] if case in result[key]]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("rules", "sglang"), default="rules")
    args = parser.parse_args()
    before, first = run_v2(args.engine, False)
    after, second = run_v2(args.engine, True)
    result = compare(before, after)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["on"]["false_answers"] or result["on"]["out_of_bounds"]:
        return 2
    return first or second or int(bool(result["regressions"]))


if __name__ == "__main__":
    sys.exit(main())
