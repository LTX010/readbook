"""Opt-in evidence diagnostics. Only the evaluator sees annotations, after inference."""

import argparse
import json
import math
import os
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import UTC, datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from time import perf_counter
from uuid import uuid4

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.reading_agent.guardrails.budget import (
    MAX_CHARS,
    MAX_CITATIONS,
    MAX_QUOTES,
    MAX_REPLANS,
    MAX_STEPS,
    REQUEST_SECONDS,
    CorrectionSettings,
)
from backend.reading_agent.observations import observer
from backend.reading_agent.tools.registry import READ_TOOLS

OUTCOMES = ("passed", "candidate_missing", "final_evidence_mismatch", "other_failure")
STAGE_CALLS = {
    "understand": "understand",
    "plan": "act",
    "analyze": "analyze",
    "reflect": "reflect",
    "replan": "replan",
    "revise_plan": "revise_plan",
    "reselect": "reselect",
}
OPERATIONS = tuple(STAGE_CALLS.values())
SELECTIONS = {"reflect", "reselect"}
# Keep the public stage names stable. Exactly one of these internal causes
# can consume a correction in the model attempt.
CORRECTION_CALLS = {
    "rewrite": "replan",
    "replan": "replan",
    "revise_plan": "revise_plan",
    "analysis_repair": "analyze",
    "reselect": "reselect",
}
FEATURES = ("event_memory", *(field.name for field in fields(CorrectionSettings)))

# A string that looks like a code may still be private adapter output. Only
# retain the V2 protocol's known labels, even for failures and review metadata.
FALLBACK_CODES = {
    "timeout",
    "unavailable",
    "invalid_response",
    "invalid_selection",
    "invalid_action",
    "budget",
}
REVIEW_CODES = {
    "",
    "plan",
    "coverage",
    "search",
    "reflect",
    "reselect",
    "final",
    "complete",
    "incomplete_selection",
    "abstain",
    "ready",
    "verified",
    "missing_fact",
    "conflict",
    "unverified",
    "not_applicable",
    "time_source",
    "recipient_action",
    "duplicate",
    "disabled",
    "budget",
    "finish",
    "no_new_evidence",
    "new_proof",
    "revise_plan",
    "revised",
    "unchanged_plan",
    "citation_limit",
    "event_proof",
    "goal_support",
    "stop",
    "incomplete_context",
    "safety_block",
    "invalid_action",
    "invalid_selection",
    "invalid_source",
    "tool_unavailable",
    "position_mismatch",
    "analysis",
    "analysis_repair",
    "rewrite",
    "replan",
    "missing_link",
    "wrong_target",
    "ambiguous",
    "new_evidence",
    "duplicate_id",
    "duplicate_group",
    "unknown_id",
    "unlinked_context",
    "duplicate_context",
    "incomplete_alternative",
    "ambiguous_group",
    "uncertified_group",
    "context_only",
    "goal_count",
    "malformed_analysis",
    "resubmitted",
}


def fallback_code(value):
    return value if value is None or value in FALLBACK_CODES else "unknown"


def network_success(call):
    return (
        call["dispatched"]
        and call["network_response"]
        and 200 <= call["http_status"] < 300
        and call["accepted"]
    )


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
    trace = RequestTrace() if enabled else None
    token = observer.set(_CheckedObserver(trace) if enabled else None)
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
                "reviews": [],
                "selections": [],
            }
        )

    def step(self, tool, source, hits, remaining, outcome, rewritten=False):
        new = [span for eid, span, *_ in hits if eid not in self.pool]
        self.pool.update((eid, span) for eid, span, *_ in hits)
        self.steps.append(
            {
                "step": len(self.steps) + 1,
                "tool": tool,
                "source": source,
                "ids": [eid for eid, *_ in hits],
                "spans": [span for _, span, *_ in hits],
                "max_input_ends": [end for _, _, end, _ in hits],
                "dependencies": [deps for _, _, _, deps in hits],
                "outcome": outcome or ("hit" if hits else "miss"),
                "new_spans": new,
                "new_count": len(new),
                "rewritten": bool(rewritten),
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
        reviews = self.attempts[-1]["reviews"]
        last = reviews[-1] if reviews else {}
        action = last.get("action")
        correction = (
            action
            if last.get("call") == len(self.calls) and CORRECTION_CALLS.get(action) == operation
            else None
        )
        self.calls.append(
            {
                "operation": operation,
                "correction": correction,
                "dispatched": False,
                "network_response": False,
                "validated": False,
                "total_tokens": None,
            }
        )

    def options(self, root, follow, remaining):
        # Never retain the payload, question, source text, goals or search hints.
        call = self.calls[-1]
        call["remaining"] = remaining
        tools = [t for t in root if t in READ_TOOLS]
        if call["operation"] == "understand":
            call["capabilities"] = tools
        else:
            call["root_tools"] = tools
            call["source_tools"] = [t for t in follow if t in READ_TOOLS]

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
        if any(not set(members) <= self.pool.keys() for members in groups.values()):
            raise DiagnosticError("Unregistered group members")
        safe = [eid if eid in self.pool or eid in groups else None for eid in ids]
        expanded = [eid for item in safe for eid in groups.get(item, (item,))]
        call = self.calls[-1]
        members = set(expanded)
        complete = (
            call["decision"] == "EVIDENCE"
            and bool(expanded)
            and None not in members
            and len(members) == len(expanded)
            and (not groups or any(set(group) == members for group in groups.values()))
        )
        selection = {
            "call": len(self.calls),
            "operation": call["operation"],
            "decision": call["decision"],
            "ids": safe,
            "groups": groups,
            "expanded_ids": expanded,
            "expanded_spans": [self.pool[eid] for eid in expanded if eid in self.pool],
            "groups_complete": complete,
        }

        self.attempts[-1]["selections"].append(selection)
        # A later conflict also supersedes the previous partial choice.
        self.attempts[-1]["selection"] = selection

    def record_review(self, event):
        # Never retain the runtime event or blindly copy any future payload fields.
        def code(value):
            return value if isinstance(value, str) and value in REVIEW_CODES else "unknown"

        def ids(values):
            return [eid for eid in values if eid in self.pool]

        review = {
            "step": len(self.steps),
            "call": len(self.calls),
            **{name: code(event.get(name, "")) for name in ("stage", "code", "action", "reason")},
            **{name: ids(event.get(name, ())) for name in ("missing_ids", "source_ids")},
            **{
                name: [code(v) for v in event.get(name, ())]
                for name in ("missing_facts", "allowed_actions")
            },
            "groups": [
                {
                    name: ids(group.get(name, ()))
                    for name in ("required_ids", "display_ids", "context_ids")
                }
                for group in event.get("groups", ())
            ],
        }
        for key in ("remaining", "remaining_chars", "remaining_quotes", "eligible", "elapsed_ms"):
            if isinstance(event.get(key), (int, float)):
                review[key] = event[key]
        goal = event.get("goal")
        if type(goal) is int and 1 <= goal < MAX_STEPS:
            review["goal"] = goal
        if review["code"] == "safety_block":
            self._end_call()
            self.attempts[-1]["failure"] = review["reason"]
        self.attempts[-1]["reviews"].append(review)

    def stage(self, name, spans):
        self.stages.append({"stage": name, "spans": spans, "ms": self.elapsed()})

    def finish(self, result):
        if (
            self.initial is None
            or not self.attempts
            or [s["stage"] for s in self.stages] != ["initial", "verify_selection", "verify"]
        ):
            raise DiagnosticError("Incomplete attempt or verification")
        if self.stages[-1]["spans"] != tuple((q["start"], q["end"]) for q in result["items"]):
            raise DiagnosticError("Incomplete selection or final intervals")
        if self.attempts[-1]["engine"] != result["engine"] or (
            self.intent is not None and self.intent != result["intent"]
        ):
            raise DiagnosticError("Inconsistent routing or attempt")
        calls = [c for attempt in self.attempts for c in attempt["calls"]]
        # A V2 "select" is local expansion, not a second provider request.
        expected = [STAGE_CALLS[t] for t in result["tools"] if t in STAGE_CALLS]
        if [c["operation"] for c in calls] != expected:
            raise DiagnosticError("Missing adapter observation")
        if result["steps"] != [
            {k: step[k] for k in ("tool", "source", "ids")} for step in self.steps
        ]:
            raise DiagnosticError("Missing tool observation")
        if result["fallback"]:
            if len(self.attempts) != 2:
                raise DiagnosticError("Missing fallback attempt")
            self.attempts[0]["failure"] = fallback_code(result["fallback"])
        for attempt in self.attempts:
            decisions = {s["call"] for s in attempt["selections"]}
            for number, call in enumerate(attempt["calls"], 1):
                failed = "failure" in attempt and call is attempt["calls"][-1]
                if failed:
                    call["failure"] = attempt["failure"]
                elif not call["validated"]:
                    raise DiagnosticError("Missing adapter result")
                if (
                    call["validated"]
                    and call["operation"] in SELECTIONS
                    and number not in decisions
                ):
                    raise DiagnosticError("Missing selection IDs")
                call["accepted"] = call["validated"] and not failed


def coverage(steps, required, cursor):
    """Return first hits by exact, in-scope source interval. Never link on quote text."""
    first = {}
    unsafe = False
    for step in steps:
        for n, (start, end) in enumerate(step["spans"]):
            limit = step["max_input_ends"][n] if "max_input_ends" in step else end
            if not 0 <= start < end <= limit <= cursor:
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


def rejection_stage(trace, required):
    if not required:
        return None
    stages = list(trace.stages)
    selected = trace.attempts[-1].get("selection")
    if selected and selected["decision"] == "EVIDENCE":
        stages.insert(0, {"spans": selected["expanded_spans"]})
    for before, after in pairwise(stages):
        if set(required) <= set(before["spans"]) and not set(required) <= set(after["spans"]):
            return after["stage"]
    return None


def reasons(trace, requested, required, covered, rejected_at):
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
    last = trace.attempts[-1]
    for reason in ("tool_unavailable", "position_mismatch"):
        if any(r["reason"] == reason for r in last["reviews"]):
            yield reason
    if any(r["code"] == "safety_block" for r in last["reviews"]):
        yield "safety_block"
        return
    if any(r["code"] == "incomplete_context" for r in last["reviews"]):
        yield "incomplete_context"
    if any(c.get("decision") == "CONFLICT" for c in last["calls"]):
        yield "model_conflict"
    selected = last.get("selection")
    if selected is not None:
        if selected["decision"] == "INSUFFICIENT" and not selected["ids"]:
            yield "model_abstained"
        elif (
            selected["decision"] == "EVIDENCE"
            and selected["ids"]
            and covered
            and not set(required) <= set(selected["expanded_spans"])
        ):
            yield "selection_incomplete"
    if rejected_at:
        yield "verification_rejected"
    elif selected and selected["decision"] == "EVIDENCE" and trace.stages:
        final = trace.stages[-1]["spans"]
        if final and set(final) != set(required):
            yield "model_citation_mismatch"


class Diagnostics:
    """Collect one run with two disjoint populations: originals and unread replays."""

    def __init__(self, suite, direct, engine):
        self.suite = suite
        self.agent_version = None
        self.features = {
            "event_memory": os.getenv("ENABLE_EVENT_MEMORY") != "0",
            **asdict(CorrectionSettings.current()),
        }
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
            and all(network_success(c) for c in calls)
        )
        events = [
            {
                "attempt": a["attempt"],
                "step": s["step"],
                "tool": s["tool"],
                "outcome": s["outcome"],
                "ids": s["ids"],
            }
            for a in trace.attempts
            for s in a["steps"]
            if s["tool"] in {"events", "memory"}
        ]
        rejected_at = rejection_stage(trace, required)
        row = {
            "case_id": case.id,
            "category": case.category,
            "book": self.books.setdefault(key, f"B{len(self.books) + 1}"),
            "cursor": case.cursor,
            "revision": revision,
            "run_kind": "replay" if replay else "primary",
            "initial_intent": trace.initial,
            "intent": result["intent"],
            "model_ready": trace.ready,
            "actual_engine": result["engine"],
            "status": result["status"],
            "fallback": fallback_code(result["fallback"]),
            "issues": list(issues),
            "tools": list(result["tools"]),
            "events": events,
            **{f"{op}_calls": sum(c["operation"] == op for c in calls) for op in OPERATIONS},
            "model_dispatched": involved,
            "model_completed": completed,
            "attempts": trace.attempts,
            "route_ms": trace.route_ms,
            "ms": ms,
            "required_spans": required,
            "final_spans": final,
            "first_seen_steps": seen,
            "rejected_at": rejected_at,
            "reasons": list(reasons(trace, self.engine, required, None not in seen, rejected_at)),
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
            "version": 2,
            "agent_version": self.agent_version,
            "features": self.features,
            "run_id": self.run_id,
            "started_at": self.created_at,
            "finished_at": datetime.now(UTC).isoformat(),
            "pipeline_version": "eval-rules",
            **candidate_metadata(root, self.suite),
            "temperature": 0 if self.engine == "sglang" else None,
            "deployment": deployment_metadata() if self.engine == "sglang" else None,
            "suite": self.suite,
            "entry": self.entry,
            "requested_engine": self.engine,
            "model_key": model_key,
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


DEPLOYMENT = {
    "weights_revision": "READBOOK_WEIGHTS_REVISION",
    "quantization": "READBOOK_QUANTIZATION",
    "service_version": "READBOOK_SGLANG_VERSION",
    "hardware": "READBOOK_HARDWARE",
}


def deployment_metadata():
    # Operator attestations, separate from the serving name confirmed by /models.
    # A revision or device identifier may contain private paths or hostnames.
    result = {}
    for key, env in DEPLOYMENT.items():
        value = os.getenv(env, "").strip()
        result[key] = (
            sha256(value.encode()).hexdigest()
            if value.lower() not in {"", "unknown", "null", "n/a", "未知"}
            and (key == "quantization" or value.lower() != "none")
            else None
        )
    return result


def candidate_metadata(root, suite):
    folder = "eval/semantic" + ("_v2" if suite == "v2" else "")
    dataset = root / folder
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, capture_output=True, check=True
        )
        clean = not status.stdout
    except (OSError, subprocess.CalledProcessError):
        clean = None
    locks = [root / "uv.lock", root / "frontend/package-lock.json"]
    prompts = root / "backend/reading_agent/llm/prompts"
    return {
        "commit": revision_id(root, "HEAD"),
        "clean": clean,
        "source_digest": source_digest(root),
        "locks_digest": file_digest(root, locks) if all(p.is_file() for p in locks) else None,
        "dataset": revision_id(root, "HEAD:" + folder),
        "dataset_digest": file_digest(
            root, sorted([*dataset.glob("*.txt"), *dataset.glob("*.jsonl")])
        ),
        "prompt_revision": revision_id(root, "HEAD:backend/reading_agent/llm/prompts"),
        "prompt_digest": file_digest(root, sorted(prompts.glob("*.py"))),
        "budget": {
            "steps": MAX_STEPS,
            "replans": MAX_REPLANS,
            "quotes": MAX_QUOTES,
            "chars": MAX_CHARS,
            "citations": MAX_CITATIONS,
            "seconds": REQUEST_SECONDS,
        },
    }


def source_digest(root):
    """Distinguish uncommitted Python changes even when two runs have the same HEAD."""
    files = sorted((root / "backend").rglob("*.py"))
    if not files:
        return None
    return file_digest(
        root,
        [
            *files,
            root / "scripts/eval_semantic.py",
            root / "scripts/evidence_diagnostics.py",
            root / "scripts/scope_replay.py",
        ],
    )


def file_digest(root, files):
    if not files:
        return None
    digest = sha256()
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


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


def corrections(rows, name):
    """Count requests and actual calls separately, even when the final answer was a refusal."""
    triggered = []
    eligible = calls = resubmitted = added = proofs = revised = rechecked = 0
    for row in rows:
        attempt = row["attempts"][0]
        if attempt["engine"] != "model":
            continue
        reviews = attempt["reviews"]
        eligible += any(
            v.get("eligible")
            and (
                v["action"] == name
                or (name == "analysis_repair" and v["stage"] == "analysis")
                or (name == "reselect" and v["code"] == "incomplete_selection")
                or (name == "replan" and v["stage"] == "search")
                or (name == "rewrite" and v["stage"] == "rewrite")
            )
            for v in reviews
        )
        indices = [i for i, call in enumerate(attempt["calls"]) if call.get("correction") == name]
        if not indices:
            continue
        triggered.append(row)
        calls += len(indices)
        added += any(v["reason"] == "new_evidence" for v in reviews)
        proofs += any(v["reason"] == "new_proof" for v in reviews)
        revised += any(v["reason"] == "revised" for v in reviews)
        resubmitted += any(v["reason"] == "resubmitted" for v in reviews)
        rechecked += any(c["operation"] == "reflect" for c in attempt["calls"][indices[0] + 1 :])
    return {
        "eligible": eligible,
        "triggered": len(triggered),
        "calls": calls,
        "passed": sum(not r["issues"] for r in triggered),
        "answerable": sum(bool(r["required_spans"]) for r in triggered),
        "answerable_passed": sum(bool(r["required_spans"]) and not r["issues"] for r in triggered),
        "correct_refusals": sum(r["outcome"] == "correct_refusal" for r in triggered),
        "unexpected_answers": sum(r["outcome"] == "unexpected_answer" for r in triggered),
        "blocked": sum("safety_block" in r["reasons"] for r in triggered),
        "new_evidence": added,
        **({"new_proof": proofs} if name == "replan" else {}),
        **({"revised": revised} if name == "revise_plan" else {}),
        "resubmitted": resubmitted,
        "reflected_after": rechecked,
    }


def summarize(rows):
    by_category, by_count = defaultdict(list), defaultdict(list)
    for r in rows:
        by_category[r["category"]].append(r)
        by_count[str(len(r["required_spans"]))].append(r)
    calls = [c for r in rows for a in r["attempts"] for c in a["calls"]]
    successes = Counter(
        c["operation"]
        for r in rows
        if r["model_dispatched"]
        for a in r["attempts"]
        for c in a["calls"]
        if network_success(c)
    )
    times = sorted(r["ms"] for r in rows)
    searches = [
        step
        for row in rows
        for attempt in row["attempts"]
        for step in attempt["steps"]
        if step["tool"] == "search"
    ]
    rewrites = [step for step in searches if step.get("rewritten")]
    required_on_rewrite = 0
    for row in rows:
        for attempt in row["attempts"]:
            rewritten_steps = {s["step"] for s in attempt["steps"] if s.get("rewritten")}
            required_on_rewrite += sum(n in rewritten_steps for n in attempt["first_seen_steps"])
    participants = [r for r in rows if r["model_completed"]]
    events = [r for r in rows if r["events"]]
    return {
        **counts(rows),
        "by_category": {key: counts(group) for key, group in sorted(by_category.items())},
        "by_required_quotes": {key: counts(group) for key, group in sorted(by_count.items())},
        "reasons": dict(Counter(reason for r in rows for reason in r["reasons"])),
        "unsafe_candidates": [
            r["case_id"] for r in rows if any(a["candidate_out_of_bounds"] for a in r["attempts"])
        ],
        "tool_counts": dict(Counter(tool for r in rows for tool in r["tools"])),
        "search": {
            "actions": len(searches),
            "rewritten": len(rewrites),
            "empty": sum(not s["ids"] for s in searches),
            "new_candidates": sum(len(s["new_spans"]) for s in searches),
            "new_from_rewrites": sum(len(s["new_spans"]) for s in rewrites),
            "required_first_seen_on_rewrite": required_on_rewrite,
        },
        **{name: corrections(rows, name) for name in CORRECTION_CALLS},
        "analysis_errors": dict(
            Counter(
                v["reason"]
                for row in rows
                for attempt in row["attempts"]
                for v in attempt["reviews"]
                if v["stage"] in {"analysis", "analysis_repair"} and v["reason"] != "resubmitted"
            )
        ),
        "events": {
            "triggered": len(events),
            "passed": sum(not r["issues"] for r in events),
            "outcomes": dict(Counter(e["outcome"] for r in events for e in r["events"])),
        },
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
            | {
                "attempted": sum(c["operation"] == op for c in calls),
                "network_success": successes[op],
                "failures": dict(
                    Counter(c["failure"] for c in calls if c["operation"] == op and "failure" in c)
                ),
            }
            for op in OPERATIONS
        },
        "total_tokens": sum(c["total_tokens"] for c in calls)
        if calls and all(c["total_tokens"] is not None for c in calls)
        else None,
        "p50_ms": times[math.ceil(len(times) * 0.50) - 1],
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
    }


def paired_scores(left, right):
    """Match by immutable annotation IDs and checkpoints, never by result order."""
    for name in (
        "version",
        "agent_version",
        "suite",
        "requested_engine",
        "model_key",
        "commit",
        "source_digest",
        "locks_digest",
        "dataset_digest",
        "prompt_digest",
        "budget",
        "deployment",
        "dataset",
        "pipeline_version",
        "prompt_revision",
        "temperature",
    ):
        if left[name] != right[name]:
            raise ValueError(f"Different {name}")

    def index(report):
        return {(r["case_id"], r["cursor"]): not r["issues"] for r in report["results"]}

    a, b = index(left), index(right)
    if (
        not a
        or a.keys() != b.keys()
        or len(a) != len(left["results"])
        or len(b) != len(right["results"])
    ):
        raise ValueError("Missing, duplicate or different cases")
    return a, b


def compare_feature(disabled, enabled, name):
    """Isolate exactly one switch and include regressions as well as gains."""
    switches = disabled["features"]
    if (
        disabled["entry"] != enabled["entry"]
        or switches[name]
        or enabled["features"] != {**switches, name: True}
    ):
        raise ValueError("Expected the same entry and one disabled/enabled switch")
    a, b = paired_scores(disabled, enabled)
    return {
        "feature": name,
        "total": len(a),
        "gains": sorted(k[0] for k in a if not a[k] and b[k]),
        "regressions": sorted(k[0] for k in a if a[k] and not b[k]),
    }


def compare_entries(selected, direct):
    if (selected["entry"], direct["entry"]) != ("selected", "direct"):
        raise ValueError("Expected selected and direct diagnostics")
    if selected["features"] != direct["features"]:
        raise ValueError("Different features")
    a, b = paired_scores(selected, direct)
    return {
        "both_passed": sum(a[k] and b[k] for k in a),
        "both_failed": sum(not a[k] and not b[k] for k in a),
        "selected_only": sorted(k[0] for k in a if a[k] and not b[k]),
        "direct_only": sorted(k[0] for k in a if b[k] and not a[k]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare selected/direct or off/on diagnostics")
    parser.add_argument("left", type=Path, help="Selected entry or feature off")
    parser.add_argument("right", type=Path, help="Direct entry or feature on")
    parser.add_argument("--feature", choices=FEATURES)
    args = parser.parse_args()
    left, right = (json.loads(p.read_text(encoding="utf8")) for p in (args.left, args.right))
    diff = (
        compare_feature(left, right, args.feature) if args.feature else compare_entries(left, right)
    )
    print(json.dumps(diff, indent=2))
