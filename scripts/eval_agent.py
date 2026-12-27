"""Exercise the reader lifecycle and compare both /ask entry points offline."""

import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.main import create_app
from backend.reading_agent.contracts import Action, ToolAction
from backend.reading_agent.llm.prompts import VERSIONS, workflow
from backend.reading_agent.llm.schemas import Analysis, Answer, Links, Reflection, TaskPlan
from backend.reading_agent.llm.sglang import Model
from backend.text import decode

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

    async def request(self, schema, prompt, data, tokens):
        result = await super().request(schema, prompt, data, tokens)
        self.counts[STAGES[schema]] += 1
        return result


def wait_ready(client, url, check, timeout):
    deadline = time.monotonic() + timeout
    while True:
        state = client.get(url).raise_for_status().json()
        if check(state):
            return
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
        intervals.append([a, b])
    expected = case["evidence"]
    status = ("EVIDENCE" if model else "RAW_ONLY") if expected else "INSUFFICIENT"
    passed = (
        intervals == expected
        and result["status"] == status
        and all(q["kind"] == "QUOTE" for q in result["items"])
        and not result["fallback"]
    )
    if not model:
        passed = passed and result["engine"] == "rules"
    else:
        required = {"plan"}
        if version == "v2":
            required.update(("understand", "analyze", "reflect"))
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
        "steps": result["steps"],
        "stages": result["tools"],
        "ms": elapsed_ms,
    }


def load_story(suite):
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


def evaluate(client, model=None, *, suite="station"):
    story, cases = load_story(suite)
    body = decode(story)
    version = client.get("/api/health").raise_for_status().json()["agent_version"]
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
        wait_ready(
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
                "direct": direct,
                "selected": selected,
                "same_spans": direct["spans"] == selected["spans"],
            }
        )
    passed = all(x["direct"]["passed"] and x["selected"]["passed"] for x in pairs)
    if model and not model.counts["extract"]:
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
        "model_calls": dict(model.counts) if model else {},
        "model": model.name if model else None,
        "prompt_versions": versions if model else {},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["rules", "sglang"], default="rules")
    parser.add_argument("--suite", choices=["station", "seed"], default="station")
    parser.add_argument("--agent-version", choices=["legacy", "v2"])
    args = parser.parse_args()
    # An inherited external-provider configuration must not activate for this benchmark.
    model = CountedModel() if args.engine == "sglang" else None
    with (
        patch.dict(os.environ, {"ENABLE_INFERENCE": "0"}),
        TemporaryDirectory() as folder,
        TestClient(
            create_app(Path(folder), model=model, samples=False, agent_version=args.agent_version)
        ) as client,
    ):
        try:
            report = evaluate(client, model, suite=args.suite)
        except RuntimeError as exc:
            report = {"passed": False, "error": str(exc)}
        report["requested_engine"] = args.engine
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
