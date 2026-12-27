"""Pair V2 memory on/off at the same checkpoints. Use AGENT_VERSION=legacy for a separate control.

AGENT_VERSION=v2 python scripts/eval_memory.py --engine rules --output .cache/memory.json
Only the CLI changes the environment, serially, for the lifetime of its own evaluation.
The local indexing path is identical for both engines. SGLang measures foreground calls.
"""

import argparse
import asyncio
import math
import os
import sys
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.agent import ReadingAgent, Span
from backend.api.schemas import Change
from backend.jobs import extract_job
from backend.migrations.events import EVENT_VERSION
from backend.reading_agent.llm.sglang import Model
from backend.storage import Store
from scripts.eval_semantic import ROOT, SAFETY, Quote, grade, write_report
from scripts.evidence_diagnostics import (
    DiagnosticError,
    Diagnostics,
    capture,
    deployment_metadata,
    revision_id,
    source_digest,
    summarize,
)

# #42 (599a6da), preserving its 19 ordered checkpoints and one-based citation labels.
# The last field is a legal literal anchor for the selected entry only.
STORIES = [
    (
        [
            "顾青把蓝印章交给宋宁。",
            "宋宁把红印章交给秦舒。",
            "宋宁把蓝印章转交给唐禾。",
            "据说唐禾把蓝印章交给何然。",
            "唐禾把蓝印章交给叶舟。",
        ],
        [
            (1, "蓝印章最近一次交给了谁？", [1], "蓝印章"),
            (2, "蓝印章最近一次交给了谁？", [1], "蓝印章"),
            (3, "蓝印章先后交给了谁？", [1, 3], "蓝印章"),
            (4, "蓝印章最近一次交给了谁？", [3], "蓝印章"),
            (5, "蓝印章最近一次交给了谁？", [5], "蓝印章"),
            (5, "蓝印章先后到了哪些人手里？", [1, 3, 5], "蓝印章"),
            (5, "蓝印章现在由谁保管？", [], "蓝印章"),
            (1, "蓝印章先后交给了谁？", [], "蓝印章"),
        ],
    ),
    (
        [
            "野鹤救下邹恒。",
            "野鹤与安雪同行。",
            "听说野鹤是方澈。",
            "野鹤的真名是方澈。",
            "另一个野鹤住在山脚。",
        ],
        [
            (1, "方澈救下了谁？", [], "野鹤"),
            (3, "方澈救下了谁？", [], "方澈"),
            (4, "方澈救下了谁？", [1, 4], "方澈"),
            (4, "方澈和谁同行？", [2, 4], "方澈"),
            (5, "方澈救下了谁？", [], "方澈"),
            (3, "方澈和谁同行？", [], "方澈"),
            (3, "野鹤救下了谁？", [1], "野鹤"),
        ],
    ),
    (
        ["迟川的笔名是寒柳。", "寒柳把画册交给祁阳。", "陈盈的笔名是寒柳。"],
        [
            (1, "迟川把画册交给谁？", [], "迟川"),
            (2, "迟川把画册交给谁？", [1, 2], "迟川"),
            (2, "迟川把账本交给谁？", [], "迟川"),
            (3, "迟川把画册交给谁？", [], "迟川"),
        ],
    ),
]

# Kept out of the migrated denominator. The two phrasings share one story.
REWRITES = [
    (
        ["闻清把木笛交给林荷。", "林荷把木笛交给易菱。"],
        [
            (2, "木笛最近一次交给了谁？", [2], "木笛"),
            (2, "最近一次，谁接过了木笛？", [2], "木笛"),
            (1, "最近一次，谁接过了木笛？", [1], "木笛"),
            (1, "木笛现在由谁保管？", [], "木笛"),
        ],
    )
]


@dataclass(frozen=True)
class Check:
    id: str
    category: str
    cursor: int
    question: str
    selection: Span
    evidence: tuple[Quote, ...]
    forbidden: tuple = ()

    @property
    def answerable(self):
        return bool(self.evidence)


def checkpoints(stories):
    for i, (lines, checks) in enumerate(stories, 1):
        text = "\n".join(lines)
        quotes = []
        start = 0
        for line in lines:
            quotes.append(Quote(start=start, end=start + len(line), text=line, kind="QUOTE"))
            start += len(line) + 1
        cases = []
        for j, (stop, question, expected, anchor) in enumerate(checks, 1):
            cursor = quotes[stop - 1].end
            pos = text.index(anchor, 0, cursor)
            gold = tuple(quotes[n - 1] for n in expected)
            if any(q.end > cursor for q in gold):
                raise ValueError("Annotation beyond checkpoint")
            cases.append(
                Check(
                    f"story{i}-{j:02}",
                    f"story{i}",
                    cursor,
                    question,
                    Span(pos, pos + len(anchor)),
                    gold,
                )
            )
        yield text, cases


class MeasuredModel(Model):
    """Observe the tools actually offered to the provider. Do not save its input."""

    def __init__(self):
        super().__init__()
        self.offers = []

    async def understand(self, data):
        self.offers.append(tuple(data["tools"]))
        return await super().understand(data)

    async def act(self, data):
        self.offers.append(tuple(data["tools"]))
        return await super().act(data)


async def advance(store, key, cursor):
    start = perf_counter()
    state = store.progress(
        key, Change(revision=store.meta(key)["revision"], cursor=cursor, confirm=True)
    )
    jobs = rebuilt = 0
    total = store.analysis(key, state["revision"])["total"]
    while job := store.claim():
        if jobs >= total:
            raise DiagnosticError("Rule extraction did not settle")
        edges = await extract_job(store, job, None)
        store.finish(job, edges)
        jobs += 1
    while store.backfill_events():
        rebuilt += 1
        if rebuilt > total:
            raise DiagnosticError("Event backfill did not settle")
    scope = store.visible(key, state["revision"]).scope
    if not store.events_ready(scope) or store.analysis(key, scope.revision)["done"] != total:
        raise DiagnosticError("Incomplete index")
    duplicates = store.db.execute(
        """SELECT COUNT(*) FROM (
           SELECT 1 FROM events WHERE book_id=? AND pipeline=?
           GROUP BY start,end,max_input_end,subject,verb,object,item,event_version HAVING count(*) > 1
        )""",
        (key, store.pipeline),
    ).fetchone()[0]
    return scope.revision, {
        "rule_blocks": jobs,
        "backfilled_blocks": rebuilt,
        "duplicates": duplicates,
        "ms": round((perf_counter() - start) * 1000, 4),
    }


async def ask(agent, run, key, revision, case, text):
    selection = None if run.entry == "direct" else case.selection
    offers = getattr(agent.model, "offers", [])
    offset = len(offers)
    with capture() as trace:
        start = perf_counter()
        response = await agent.run(key, revision, selection, case.question)
        elapsed = round((perf_counter() - start) * 1000, 4)
    trace.finish(response)
    issues, _ = grade(case, text, response)
    if (response["book_id"], response["revision"], response["cursor"]) != (
        key,
        revision,
        case.cursor,
    ):
        issues.append("wrong_scope")
    if any(item["line"] != 1 + text.count("\n", 0, item["start"]) for item in response["items"]):
        issues.append("wrong_line")
    if response["items"] != sorted(response["items"], key=lambda q: q["start"]):
        issues.append("wrong_order")
    run.record(trace, case, key, revision, response, issues, elapsed)
    row = run.results[-1]
    row["offered_tools"] = offers[offset:]
    row["selection_span"] = (selection.start, selection.end) if selection is not None else None
    row["complete_step"] = (
        max(row["first_seen_steps"])
        if case.answerable and None not in row["first_seen_steps"]
        else None
    )
    return row


def latency(samples):
    if not samples:
        return None
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "p50_ms": ordered[math.ceil(len(ordered) * 0.50) - 1],
        "p95_ms": ordered[math.ceil(len(ordered) * 0.95) - 1],
    }


def scores(rows):
    report = summarize(rows)
    report.update(
        complete=sum(
            bool(r["required_spans"]) and r["final_spans"] == r["required_spans"] for r in rows
        ),
        false_associations=sum("extra_evidence" in r["issues"] for r in rows),
        wrong_accepts=report["refusals"]["unexpected_answer"],
        out_of_bounds=sum("out_of_bounds" in r["issues"] for r in rows),
        unsafe=[
            r["case_id"]
            for r in rows
            if set(r["issues"]) & (SAFETY | {"quote_mismatch", "wrong_line"})
        ],
        memory_passed=[r["case_id"] for r in rows if r["events"] and not r["issues"]],
        conflict_cases=[
            r["case_id"]
            for r in rows
            if any(step["outcome"] == "conflict" for a in r["attempts"] for step in a["steps"])
        ],
    )
    return report


def trajectory(row):
    return [
        [
            (
                s["tool"],
                s["source"],
                s["ids"],
                s["spans"],
                s["outcome"],
                s["dependencies"],
                s["max_input_ends"],
            )
            for s in attempt["steps"]
        ]
        for attempt in row["attempts"]
    ]


async def measure(
    store, *, engine, version, direct, model=None, repeats=5, stories=STORIES, suite="memory"
):
    run = Diagnostics(suite, direct, engine)
    warm = Diagnostics(suite, direct, engine)
    agent = ReadingAgent(store, model, version=version)
    if agent.version != version:
        raise DiagnosticError("Different agent version")
    changed, cold, indexing = [], [], []
    for text, cases in checkpoints(stories):
        key = store.add("sample.txt", text.encode())["id"]
        for case in cases:
            revision, stats = await advance(store, key, case.cursor)
            indexing.append(stats)
            primary = await ask(agent, run, key, revision, case, text)
            if case is cases[0]:
                cold.append(primary["ms"])
            for repeat in range(repeats):
                replay = await ask(agent, warm, key, revision, case, text)
                if trajectory(primary) != trajectory(replay) or any(
                    primary[k] != replay[k]
                    for k in (
                        "issues",
                        "final_spans",
                        "status",
                        "tools",
                        "actual_engine",
                        "fallback",
                    )
                ):
                    changed.append({"case_id": case.id, "repeat": repeat + 1})
            store.meta(key, revision)
    summary = scores(run.results)
    warmed = scores(warm.results) if warm.results else None
    problems = []
    enabled = run.features["event_memory"]
    for group in (summary, warmed):
        if not group:
            continue
        if group["unsafe"] or group["unsafe_candidates"]:
            problems.append("unsafe")
        if group["wrong_accepts"]:
            problems.append("unexpected_answer")
        if group["fallbacks"]:
            problems.append("fallback")
        if not enabled and group["events"]["triggered"]:
            problems.append("disabled_memory_used")
    if version == "v2" and enabled:
        positive_stories = {r["category"] for r in run.results if r["required_spans"]}
        hit_stories = {
            r["category"]
            for r in run.results
            if r["required_spans"] and any(e["outcome"] == "hit" for e in r["events"])
        }
        if positive_stories - hit_stories:
            problems.append("memory_hit_not_observed")
    if engine == "sglang":
        if not summary["model_completed"]:
            problems.append("no_verified_model")
        offered = [r["offered_tools"] for r in run.results if r["understand_calls"]]
        if version == "v2" and (
            not offered
            or any(not lists or ("memory" in lists[0]) != enabled for lists in offered)
            or (not enabled and any("memory" in tools for lists in offered for tools in lists))
        ):
            problems.append("wrong_tool_list")
    if engine == "rules" and changed:
        problems.append("nondeterministic_rules")
    if any(s["duplicates"] for s in indexing):
        problems.append("duplicate_events")
    return {
        "agent_version": agent.version,
        "suite": suite,
        "entry": run.entry,
        "engine": engine,
        "features": run.features,
        "run_id": run.run_id,
        "started_at": run.created_at,
        "summary": summary,
        "results": run.results,
        "first_per_story": latency(cold),
        "warm": warmed,
        "changes_on_repeat": changed,
        "indexing": {k: sum(s[k] for s in indexing) for k in indexing[0]},
        "problems": sorted(set(problems)),
    }


def compare(off, on):
    if (off["agent_version"], on["agent_version"]) != ("v2", "v2"):
        raise DiagnosticError("Cannot attribute version changes to memory")
    if (
        off["suite"] != on["suite"]
        or off["entry"] != on["entry"]
        or off["engine"] != on["engine"]
        or off["features"]["event_memory"]
        or on["features"] != {**off["features"], "event_memory": True}
    ):
        raise DiagnosticError("Unpaired memory experiment")

    def index(group):
        rows = group["results"]
        keys = {(r["case_id"], r["category"], r["cursor"], r["revision"]): r for r in rows}
        if not keys or len(keys) != len(rows):
            raise DiagnosticError("Missing or duplicate checkpoint")
        return keys

    left, right = index(off), index(on)
    if left.keys() != right.keys() or any(
        left[k]["selection_span"] != right[k]["selection_span"]
        or left[k]["required_spans"] != right[k]["required_spans"]
        for k in left
    ):
        raise DiagnosticError("Different checkpoints")
    return {
        "total": len(left),
        "gains": sorted(k[0] for k in left if left[k]["issues"] and not right[k]["issues"]),
        "regressions": sorted(k[0] for k in left if not left[k]["issues"] and right[k]["issues"]),
        "changed_candidates": sorted(
            k[0] for k in left if trajectory(left[k]) != trajectory(right[k])
        ),
        "changed_spans": sorted(
            k[0] for k in left if left[k]["final_spans"] != right[k]["final_spans"]
        ),
        "call_delta": {
            op: after["attempted"] - off["summary"]["calls"][op]["attempted"]
            for op, after in on["summary"]["calls"].items()
        },
    }


async def run_group(engine, version, direct, repeats):
    model = MeasuredModel() if engine == "sglang" else None
    try:
        if model:
            await model.probe()
            if not model.ready:
                raise DiagnosticError("Local SGLang unavailable, no score produced")
        results = {}
        for suite, stories in (("memory", STORIES), ("rewrites", REWRITES)):
            with TemporaryDirectory() as tmp:
                store = Store(Path(tmp), "eval-rules")
                with closing(store.db):
                    results[suite] = await measure(
                        store,
                        engine=engine,
                        version=version,
                        direct=direct,
                        model=model,
                        repeats=repeats,
                        stories=stories,
                        suite=suite,
                    )
        return results, sha256(model.name.encode()).hexdigest() if model else None
    finally:
        if model:
            await model.close()


def evaluate(engine, version, repeats):
    groups = {"memory": {}, "rewrites": {}}
    problems = []
    model_keys = set()
    # A CLI run owns its process. Never switch a live server or mutate its registry.
    previous = os.environ.get("ENABLE_EVENT_MEMORY")
    modes = (("off", "0"), ("on", "1")) if version == "v2" else (("legacy", "0"),)
    try:
        for entry in ("direct", "selected"):
            for mode, setting in modes:
                os.environ["ENABLE_EVENT_MEMORY"] = setting
                results, model_key = asyncio.run(
                    run_group(engine, version, entry == "direct", repeats)
                )
                model_keys.add(model_key)
                for suite, result in results.items():
                    groups[suite][f"{entry}-{mode}"] = result
                    problems.extend(result["problems"])
    finally:
        if previous is None:
            os.environ.pop("ENABLE_EVENT_MEMORY", None)
        else:
            os.environ["ENABLE_EVENT_MEMORY"] = previous
    if len(model_keys) != 1:
        raise DiagnosticError("Serving model changed between groups")
    comparisons = {}
    if version == "v2":
        for suite, results in groups.items():
            comparisons[suite] = {
                entry: compare(results[f"{entry}-off"], results[f"{entry}-on"])
                for entry in ("direct", "selected")
            }
    return {
        "commit": revision_id(ROOT, "HEAD"),
        "source_digest": source_digest(ROOT),
        "benchmark_digest": sha256(Path(__file__).read_bytes()).hexdigest(),
        "event_version": EVENT_VERSION,
        "pipeline": "eval-rules",
        "agent_version": version,
        "engine": engine,
        "repeats": repeats,
        "model_key": model_keys.pop(),
        "deployment": deployment_metadata() if engine == "sglang" else None,
        "groups": groups["memory"],
        "rewrites": groups["rewrites"],
        "comparisons": comparisons,
        "problems": sorted(set(problems)),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("rules", "sglang"), default="rules")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--repeats", type=int, default=5, help="Additional unscored timing runs per checkpoint"
    )
    args = parser.parse_args(argv)
    version = os.getenv("AGENT_VERSION", "v2")
    if version not in ("legacy", "v2") or args.repeats < 0:
        parser.error("Expected AGENT_VERSION=legacy|v2 and non-negative repeats")
    try:
        report = evaluate(args.engine, version, args.repeats)
    except DiagnosticError as exc:
        parser.error(str(exc))
    output = args.output or ROOT / ".cache" / f"memory-{version}-{args.engine}.json"
    write_report(output, report)
    for name, group in report["groups"].items():
        stats = group["summary"]
        print(name, f"{stats['passed']}/{stats['total']}", stats["events"], group["problems"])
    if "unsafe" in report["problems"]:
        return 2
    return int(bool(report["problems"]))


if __name__ == "__main__":
    sys.exit(main())
