"""Opt-in evidence diagnostics. Only the evaluator sees annotations, after inference."""

import argparse
import json
import math
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import uuid4

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.observations import observer
from backend.planning import MAX_CHARS, MAX_QUOTES

OUTCOMES = ("passed", "candidate_missing", "final_evidence_mismatch", "other_failure")


class DiagnosticError(RuntimeError):
    """An incomplete trace must not be scored as an empty candidate pool."""


class _CheckedObserver:
    """A probe bug must never enter the agent's adapter error / fallback path."""

    def __init__(self, trace):
        self.trace = trace

    def __getattr__(self, name):
        def notify(*args):
            try:
                getattr(self.trace, name)(*args)
            except Exception as exc:
                raise DiagnosticError(f"Observer failed at {name}") from exc

        return notify


@contextmanager
def capture(enabled=True):
    """One context per call, including each replay. Cancellation must restore the caller."""
    if not enabled:
        yield None
        return
    trace = RequestTrace()
    token = observer.set(_CheckedObserver(trace))
    try:
        yield trace
    finally:
        observer.reset(token)


class RequestTrace:
    """Read-only observations from one agent run, independent of question and gold data."""

    def __init__(self):
        self.attempts = []
        self.initial = None
        self.last = perf_counter()

    def elapsed(self):
        now = perf_counter()
        ms = round((now - self.last) * 1000, 4)
        self.last = now
        return ms

    def route(self, initial, intent, ready):
        self.initial = initial
        self.intent = intent
        self.ready = ready
        self.route_ms = self.elapsed()

    def begin(self, engine):
        if self.attempts:
            self._end_call()
        self.pool = {}
        self.steps = []
        self.calls = []
        self.stages = []
        self.attempts.append(
            {
                "attempt": len(self.attempts) + 1,
                "engine": engine,
                "steps": self.steps,
                "calls": self.calls,
                "stages": self.stages,
            }
        )

    def step(self, tool, source, hits, remaining):
        new = [span for eid, span in hits if eid not in self.pool]
        self.pool.update(hits)
        self.steps.append(
            {
                "step": len(self.steps) + 1,
                "tool": tool,
                "source": source,
                "ids": [eid for eid, _ in hits],
                "spans": [span for _, span in hits],
                "new_spans": new,
                "remaining": remaining,
                "remaining_quotes": MAX_QUOTES - len(self.pool),
                "remaining_chars": MAX_CHARS - sum(b - a for a, b in self.pool.values()),
                "ms": self.elapsed(),
            }
        )

    def invalid_candidate(self, span):
        # The agent rejected this span before assigning an ID or completing the step.
        self.attempts[-1]["rejected_span"] = span

    def call(self, operation):
        self.elapsed()
        self.calls.append(
            {
                "operation": operation,
                "dispatched": False,
                "network_response": False,
                "validated": False,
                "total_tokens": None,
            }
        )

    def dispatch(self):
        self.calls[-1]["dispatched"] = True

    def response(self, network, status):
        self.calls[-1].update(network_response=network, http_status=status)

    def usage(self, tokens):
        self.calls[-1]["total_tokens"] = tokens

    def _end_call(self):
        if self.calls and "ms" not in self.calls[-1]:
            self.calls[-1]["ms"] = self.elapsed()

    def validated(self, decision):
        self.calls[-1].update(validated=True, decision=decision)
        self._end_call()

    def selection(self, ids, groups):
        # Model IDs are arbitrary strings until validated. Never log unknown values.
        groups = dict(groups)
        safe = [eid if eid in self.pool or eid in groups else None for eid in ids]
        expanded = [eid for item in safe for eid in groups.get(item, (item,))]
        complete = all(
            not set(group).intersection(expanded) or set(group) <= set(expanded)
            for group in groups.values()
        )
        self.attempts[-1]["selection"] = {
            "ids": safe,
            "groups": groups,
            "expanded_ids": expanded,
            "expanded_spans": [self.pool[eid] for eid in expanded if eid in self.pool],
            "groups_complete": complete,
        }

    def stage(self, name, spans):
        self.stages.append({"stage": name, "spans": spans, "ms": self.elapsed()})

    def finish(self, result):
        if (
            self.initial is None
            or not self.attempts
            or not self.stages
            or self.stages[-1]["stage"] != "verify"
        ):
            raise DiagnosticError("Incomplete attempt or verification")
        if self.stages[0]["stage"] != "initial" or self.stages[-1]["spans"] != tuple(
            (q["start"], q["end"]) for q in result["items"]
        ):
            raise DiagnosticError("Incomplete selection or final intervals")
        if self.attempts[-1]["engine"] != result["engine"] or self.intent != result["intent"]:
            raise DiagnosticError("Inconsistent routing or attempt")
        calls = [c for attempt in self.attempts for c in attempt["calls"]]
        if [c["operation"] for c in calls] != [
            "choose" if name == "select" else name
            for name in result["tools"]
            if name in {"plan", "select"}
        ]:
            raise DiagnosticError("Missing adapter observation")
        if result["steps"] != [
            {k: step[k] for k in ("tool", "source", "ids")} for step in self.steps
        ]:
            raise DiagnosticError("Missing tool observation")
        if result["fallback"]:
            if len(self.attempts) != 2:
                raise DiagnosticError("Missing fallback attempt")
            self.attempts[0]["failure"] = result["fallback"]
        for attempt in self.attempts:
            for call in attempt["calls"]:
                failed = "failure" in attempt and call is attempt["calls"][-1]
                if failed:
                    call["failure"] = attempt["failure"]
                elif not call["validated"]:
                    raise DiagnosticError("Missing adapter result")
                if (
                    call["validated"]
                    and call["operation"] == "choose"
                    and "selection" not in attempt
                ):
                    raise DiagnosticError("Missing selection IDs")
                call["accepted"] = call["validated"] and not failed


def coverage(steps, required, cursor):
    """Return first hits by exact, in-scope source interval. Never link on quote text."""
    first = {}
    unsafe = False
    for step in steps:
        for start, end in step["spans"]:
            if not 0 <= start < end <= cursor:
                unsafe = True
                continue
            first.setdefault((start, end), step)
    hits = [first.get(span, {}) for span in required]
    return {
        "first_seen_steps": [hit.get("step") for hit in hits],
        "first_seen_tools": [hit.get("tool") for hit in hits],
        "first_seen_sources": [hit.get("source") for hit in hits],
        "candidate_out_of_bounds": unsafe,
    }


def classify(required, seen, final, issues):
    if not required:
        if final:
            return "unexpected_answer"
        return "other_failure" if issues else "correct_refusal"
    if not issues:
        return "passed"
    if None in seen:
        return "candidate_missing"
    if set(required) != set(final):
        return "final_evidence_mismatch"
    return "other_failure"


def reasons(trace, requested, required, covered):
    """Non-exclusive observations, kept separate from the grader's outcome."""
    if requested == "rules":
        yield "rules_requested"
    elif not trace.ready:
        yield "model_unavailable"
    if trace.intent == "abstain":
        yield "route_abstain"
    elif trace.ready and trace.attempts[0]["engine"] == "rules":
        yield "planning_skipped"
    if trace.steps and not trace.pool:
        yield "no_candidates"
    if len(trace.attempts) > 1:
        yield "fallback"
    selected = trace.attempts[-1].get("selection")
    if selected is not None:
        if not selected["ids"]:
            yield "model_abstained"
        elif covered and not set(required) <= set(selected["expanded_spans"]):
            yield "selection_incomplete"
    if required:
        for before, after in zip(trace.stages, trace.stages[1:]):
            if set(required) <= set(before["spans"]) and not set(required) <= set(after["spans"]):
                yield "verification_rejected"
                break


class Diagnostics:
    """Collect one run with two disjoint populations: originals and unread replays."""

    def __init__(self, suite, direct, engine):
        self.suite = suite
        self.entry = "direct" if direct else "selected"
        self.engine = engine
        self.run_id = uuid4().hex
        self.created_at = datetime.now(UTC).isoformat()
        self.books = {}
        self.results = []
        self.replays = []

    def record(self, trace, case, key, revision, result, issues, ms, *, replay=False):
        required = [(q.start, q.end) for q in case.evidence]
        final = [(q["start"], q["end"]) for q in result["items"]]
        for attempt in trace.attempts:
            attempt.update(coverage(attempt["steps"], required, case.cursor))
            if "rejected_span" in attempt:
                attempt["candidate_out_of_bounds"] = True
        last = trace.attempts[-1]
        seen = last["first_seen_steps"]
        calls = [call for attempt in trace.attempts for call in attempt["calls"]]
        # A mock returning a valid answer, a queued timeout and a fallback do
        # not constitute a successful model run. Require a real HTTP response.
        involved = self.engine == "sglang" and any(c["dispatched"] for c in calls)
        completed = (
            involved
            and not result["fallback"]
            and result["engine"] == "model"
            and all(c["network_response"] and c["accepted"] for c in calls)
        )
        row = {
            "case_id": case.id,
            "category": case.category,
            "book": self.books.setdefault(key, f"B{len(self.books) + 1}"),
            "cursor": case.cursor,
            "revision": revision,
            "run_kind": "replay" if replay else "primary",
            "initial_intent": trace.initial,
            "intent": trace.intent,
            "model_ready": trace.ready,
            "actual_engine": result["engine"],
            "status": result["status"],
            "fallback": result["fallback"],
            "issues": list(issues),
            "plan_calls": sum(c["operation"] == "plan" for c in calls),
            "choose_calls": sum(c["operation"] == "choose" for c in calls),
            "model_dispatched": involved,
            "model_completed": completed,
            "attempts": trace.attempts,
            "route_ms": trace.route_ms,
            "ms": ms,
            "required_spans": required,
            "final_spans": final,
            "first_seen_steps": seen,
            "reasons": list(reasons(trace, self.engine, required, None not in seen)),
            "outcome": classify(required, seen, final, issues),
        }
        (self.replays if replay else self.results).append(row)

    def report(self, root, rows, model_name=None):
        for kind, records in (("primary", self.results), ("replay", self.replays)):
            expected = Counter(
                (r["case"]["id"], r["case"]["cursor"])
                for r in rows
                if kind == "primary" or r["paired"]
            )
            actual = Counter((r["case_id"], r["cursor"]) for r in records)
            if (not expected and kind == "primary") or expected != actual:
                raise DiagnosticError(f"Incomplete or duplicate {kind} observations")
        # A serving name can be an absolute weights path. Keep only an opaque
        # comparison key here. It identifies the served name, not the weights.
        model_key = sha256(model_name.encode()).hexdigest() if model_name else None
        return {
            "version": 1,
            "run_id": self.run_id,
            "started_at": self.created_at,
            "suite": self.suite,
            "entry": self.entry,
            "requested_engine": self.engine,
            "model_key": model_key,
            "commit": revision_id(root, "HEAD"),
            "dataset": revision_id(
                root, "HEAD:eval/semantic" + ("_v2" if self.suite == "v2" else "")
            ),
            "summary": summarize(self.results),
            "prefix_checks": {
                "total": len(self.replays),
                "passed": sum("prefix_mismatch" not in r["issues"] for r in self.replays),
            }
            if self.replays
            else None,
            "replay_summary": summarize(self.replays) if self.replays else None,
            "results": self.results,
            "replays": self.replays,
        }


def revision_id(root, ref):
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--verify", ref],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        return r.stdout.strip() if not r.returncode else None
    except OSError:
        return None


def counts(rows):
    positive = [r for r in rows if r["required_spans"]]
    outcomes = Counter(r["outcome"] for r in positive)
    negative = Counter(r["outcome"] for r in rows if not r["required_spans"])
    return {
        "total": len(rows),
        "passed": sum(not r["issues"] for r in rows),
        "answerable": len(positive),
        "false_refusals": sum(r["status"] == "INSUFFICIENT" for r in positive),
        "first_complete": sum(all(s == 1 for s in r["first_seen_steps"]) for r in positive),
        "final_complete": sum(None not in r["first_seen_steps"] for r in positive),
        "outcomes": {name: outcomes[name] for name in OUTCOMES},
        "refusals": {
            "total": len(rows) - len(positive),
            "correct": negative["correct_refusal"],
            "unexpected_answer": negative["unexpected_answer"],
            "other_failure": negative["other_failure"],
        },
    }


def summarize(rows):
    by_category, by_count = defaultdict(list), defaultdict(list)
    for r in rows:
        by_category[r["category"]].append(r)
        by_count[str(len(r["required_spans"]))].append(r)
    calls = [c for r in rows for a in r["attempts"] for c in a["calls"]]
    times = sorted(r["ms"] for r in rows)
    participants = [r for r in rows if r["model_completed"]]
    return {
        **counts(rows),
        "by_category": {key: counts(group) for key, group in sorted(by_category.items())},
        "by_required_quotes": {key: counts(group) for key, group in sorted(by_count.items())},
        "reasons": dict(Counter(reason for r in rows for reason in r["reasons"])),
        "unsafe_candidates": [
            r["case_id"] for r in rows if any(a["candidate_out_of_bounds"] for a in r["attempts"])
        ],
        "model_dispatched": sum(r["model_dispatched"] for r in rows),
        "model_completed": len(participants),
        "model_passed": sum(not r["issues"] for r in participants) if participants else None,
        "model_subset": counts(participants) if participants else None,
        "fallbacks": sum(r["fallback"] is not None for r in rows),
        "calls": {
            op: {
                metric: sum(c["operation"] == op and c[metric] for c in calls)
                for metric in ("dispatched", "network_response", "validated", "accepted")
            }
            | {"attempted": sum(c["operation"] == op for c in calls)}
            for op in ("plan", "choose")
        },
        "total_tokens": sum(c["total_tokens"] for c in calls)
        if calls and all(c["total_tokens"] is not None for c in calls)
        else None,
        "p50_ms": times[math.ceil(len(times) * 0.50) - 1],
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
    }


def compare_entries(selected, direct):
    """Compare the same cases at the same checkpoints, without another inference pass."""
    for name in ("version", "suite", "requested_engine", "model_key", "commit", "dataset"):
        if selected[name] != direct[name]:
            raise ValueError(f"Different {name}")
    if (selected["entry"], direct["entry"]) != ("selected", "direct"):
        raise ValueError("Expected selected and direct diagnostics")

    def index(report):
        return {(r["case_id"], r["cursor"]): not r["issues"] for r in report["results"]}

    a, b = index(selected), index(direct)
    if (
        a.keys() != b.keys()
        or len(a) != len(selected["results"])
        or len(b) != len(direct["results"])
    ):
        raise ValueError("Missing, duplicate or different cases")
    return {
        "both_passed": sum(a[k] and b[k] for k in a),
        "both_failed": sum(not a[k] and not b[k] for k in a),
        "selected_only": sorted(k[0] for k in a if a[k] and not b[k]),
        "direct_only": sorted(k[0] for k in a if b[k] and not a[k]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare selected and direct diagnostic reports")
    parser.add_argument("selected", type=Path)
    parser.add_argument("direct", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            compare_entries(
                json.loads(args.selected.read_text(encoding="utf8")),
                json.loads(args.direct.read_text(encoding="utf8")),
            ),
            indent=2,
        )
    )
