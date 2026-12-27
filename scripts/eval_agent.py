"""Exercise the reader lifecycle and compare both /ask entry points offline."""

import argparse
import hashlib
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.reading_agent.contracts import Action, ToolAction
from backend.reading_agent.llm.prompts import VERSIONS, workflow
from backend.reading_agent.llm.schemas import Analysis, Answer, Links, Reflection, TaskPlan
from backend.reading_agent.llm.sglang import Model
from backend.text import TextIndex, chapters, decode

DATA = ROOT / "eval" / "generalization"


STAGES = {
    TaskPlan: "understand",
    ToolAction: "plan",
    Analysis: "analyze",
    Reflection: "reflect",
    Action: "plan",
    Answer: "choose",
    Links: "extract",
}


class CountedModel(Model):
    """Count validated SGLang responses separately from readiness probes."""

    def __init__(self):
        super().__init__()
        self.counts = Counter()
        self.attempts = Counter()
        self.responses = Counter()
        self.latencies = []
        self.client.event_hooks["response"].append(self._response)

    async def _response(self, response):
        if (
            response.request.method == "POST"
            and response.is_success
            and response.extensions.get("network_stream") is not None
        ):
            name = json.loads(response.request.content)["response_format"]["json_schema"]["name"]
            self.responses[name] += 1

    async def request(self, schema, prompt, data, tokens):
        op = STAGES.get(schema, schema.__name__)
        self.attempts[op] += 1
        start = time.monotonic()
        try:
            result = await super().request(schema, prompt, data, tokens)
        finally:
            self.latencies.append((op, round((time.monotonic() - start) * 1000, 2)))
        self.counts[op] += 1
        return result


def wait_ready(client, url, check, timeout):
    deadline = time.monotonic() + timeout
    while True:
        state = client.get(url).raise_for_status().json()
        if check(state):
            return state
        if state.get("failed") or time.monotonic() >= deadline:
            if url == "/api/health":
                raise RuntimeError("Local SGLang model did not become ready")
            raise RuntimeError("Background analysis did not finish")
        time.sleep(0.1)


def check_answer(client, path, book, case, entry, body, model, version):
    request = {"revision": book["revision"], "question": case["question"]}
    if entry == "selected":
        start, end = case["selection"]
        request["selection"] = {"start": start, "end": end}
    before = model.counts.copy() if model else Counter()
    sent = model.attempts.copy() if model else Counter()
    received = model.responses.copy() if model else Counter()
    offset = len(model.latencies) if model else 0
    start_time = time.monotonic()
    result = client.post(path + "/ask", json=request).raise_for_status().json()
    elapsed_ms = round((time.monotonic() - start_time) * 1000, 2)
    counts = dict(model.counts - before) if model else {}
    if (result["book_id"], result["revision"], result["cursor"]) != (
        book["id"],
        book["revision"],
        book["cursor"],
    ):
        raise RuntimeError("Wrong book or progress snapshot")
    intervals = []
    index = TextIndex(body, chapters(body))
    for item in result["items"]:
        a, b = item["start"], item["end"]
        if not 0 <= a < b <= book["cursor"] or body[a:b] != item["text"]:
            raise RuntimeError("Invalid citation")
        source = (
            client.get(
                path + "/source", params={"revision": book["revision"], "start": a, "end": b}
            )
            .raise_for_status()
            .json()
        )
        if any(source[k] != item[k] for k in ("start", "end", "text", "line")):
            raise RuntimeError("Source preview differs from the citation")
        if (
            source["line"] != body.count("\n", 0, a) + 1
            or any(source[k] != v for k, v in index.position(a).items())
            or source["book_id"] != book["id"]
            or source["cursor"] != book["cursor"]
            or source["revision"] != book["revision"]
        ):
            raise RuntimeError("Source preview crossed the authorized scope")
        intervals.append([a, b])
    now = client.get(path + "/page").raise_for_status().json()["book"]
    if any(now[k] != book[k] for k in ("id", "revision", "cursor", "view_offset")):
        raise RuntimeError("Question or preview changed the reader position")
    expected = case["evidence"]
    status = ("EVIDENCE" if model else "RAW_ONLY") if expected else "INSUFFICIENT"
    passed = (
        intervals == expected
        and result["status"] == status
        and [q["kind"] for q in result["items"]] == case.get("kinds", ["QUOTE"] * len(expected))
        and not result["fallback"]
    )
    if not model:
        passed = passed and result["engine"] == "rules"
    else:
        required = {"plan"}
        if version == "v2":
            required.add("understand")
            if expected:
                required.update(("analyze", "reflect"))
                passed = passed and "select" in result["tools"]
        elif expected:
            required.add("choose")
        passed = passed and result["engine"] == "model" and required <= counts.keys()
    return {
        "entry": entry,
        "passed": passed,
        "status": result["status"],
        "spans": intervals,
        "engine": result["engine"],
        "fallback": result["fallback"],
        "calls": counts,
        "attempts": dict(model.attempts - sent) if model else {},
        "responses": dict(model.responses - received) if model else {},
        "stage_ms": model.latencies[offset:] if model else [],
        "answerable": bool(expected),
        "selected": "select" in result["tools"],
        "steps": result["steps"],
        "stages": result["tools"],
        "ms": elapsed_ms,
    }


def load_story(suite):
    if suite == "silver":
        return (DATA / "silver.txt").read_bytes().rstrip(b"\n"), json.loads(
            (DATA / "silver.json").read_text(encoding="utf8")
        )
    if suite == "station":
        cases = json.loads((DATA / "station.json").read_text(encoding="utf8"))
        return (DATA / "station.txt").read_bytes(), cases
    if suite != "seed":
        raise ValueError("Unknown suite")
    frozen = ROOT / "eval" / "semantic_v2"
    rows = (frozen / "cases.jsonl").read_text(encoding="utf8").splitlines()
    case = next(row for row in map(json.loads, rows) if row["id"] == "seed-05")
    spans = [[q["start"], q["end"]] for q in case["evidence"]]
    # Only the question, selection and progress are sent to the app.
    full = {**case, "evidence": spans}
    rollback = {**case, "id": "seed-05-rollback", "cursor": spans[-2][1], "evidence": []}
    return (frozen / "seed.txt").read_bytes(), [full, rollback]


def evaluate(client, model=None, *, suite="station", fixture=None):
    story, cases = fixture if fixture else load_story(suite)
    body = decode(story)
    health = client.get("/api/health").raise_for_status().json()
    if not health["app"] or not health["database"] or health["external"]:
        raise RuntimeError("Reader or local database unavailable")
    version = health["agent_version"]
    calls_before = model.counts.copy() if model else Counter()
    if model:
        wait_ready(client, "/api/health", lambda s: s["model"] and not s["external"], 15)
    book = (
        client.post("/api/books", files={"file": (suite + ".txt", story)}).raise_for_status().json()
    )
    path = "/api/books/" + book["id"]
    pairs = []
    for case in cases:
        old_revision = book["revision"]
        book = (
            client.patch(
                path + "/progress",
                json={"revision": old_revision, "cursor": case["cursor"], "confirm": True},
            )
            .raise_for_status()
            .json()
        )
        if book["revision"] != old_revision:
            stale = client.post(
                path + "/ask", json={"revision": old_revision, "question": case["question"]}
            )
            if stale.status_code != 409 or stale.json()["code"] != "SCOPE_CHANGED":
                raise RuntimeError("Expired request accepted")
        analysis = wait_ready(
            client,
            path + "/analysis?revision=" + str(book["revision"]),
            lambda s: s["done"] == s["total"] > 0,
            60,
        )
        direct, selected = [
            check_answer(client, path, book, case, mode, body, model, version)
            for mode in ("direct", "selected")
        ]
        pairs.append(
            {
                "id": case["id"],
                "cursor": case["cursor"],
                "revision": book["revision"],
                "background": {k: analysis[k] for k in ("total", "done", "failed")},
                "direct": direct,
                "selected": selected,
                "same_spans": direct["spans"] == selected["spans"],
            }
        )
    passed = all(x["direct"]["passed"] and x["selected"]["passed"] for x in pairs)
    calls = model.counts - calls_before if model else Counter()
    if model and not calls["extract"]:
        passed = False
    versions = (
        {"workflow": workflow.VERSION, "extract": VERSIONS["extract"]}
        if version == "v2"
        else VERSIONS
    )
    return {
        "suite": suite,
        "agent_version": version,
        "passed": passed,
        "pairs": pairs,
        "model_calls": dict(calls),
        "model": model.name.rsplit("/", 1)[-1] if model else None,
        "story_digest": hashlib.sha256(story).hexdigest(),
        "prompt_versions": versions if model else {},
    }


def main():
    from backend.agent import configured_version
    from scripts.release_scenarios import HOLDOUT, release, scenario

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["rules", "sglang"])
    parser.add_argument(
        "--suite", choices=["station", "seed", "silver", "holdout"], default="station"
    )
    parser.add_argument("--agent-version", choices=["legacy", "v2"])
    parser.add_argument("--scenario", choices=["release"])
    parser.add_argument("--reports-dir", type=Path)
    parser.add_argument("--holdout", type=Path, default=HOLDOUT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.scenario and (not args.reports_dir or args.agent_version):
        parser.error("release requires --reports-dir and runs both agent versions")
    if args.output and args.output.exists():
        parser.error("choose a new output file to preserve previous runs")
    if args.scenario and os.getenv("ENABLE_INFERENCE") == "external":
        parser.error("external providers cannot be used for acceptance")
    engine = args.engine or (
        "sglang" if args.scenario and os.getenv("ENABLE_INFERENCE") == "1" else "rules"
    )
    try:
        if args.scenario:
            report = release(args.reports_dir, args.holdout, engine=engine)
            report["passed"] = not report["blockers"]
        else:
            report = scenario(
                configured_version(args.agent_version), args.suite, engine, folder=args.holdout
            )
    except (httpx.HTTPError, ValueError, RuntimeError, KeyError, OSError, TypeError) as exc:
        report = {"passed": False, "decision": "hold", "blockers": [type(exc).__name__]}
    report["requested_engine"] = engine
    data = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8") as stream:
            stream.write(data + "\n")
    else:
        print(data)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
