"""Paired abstention and citation evaluation on a local copy of 斗破苍穹."""

import argparse
import asyncio
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agent import ReadingAgent, Span
from backend.storage import Store
from backend.text import HEADING, decode, search_passages
from scripts.eval_semantic import RecallAgent, advance, recall_summary

CASES = ROOT / "eval" / "doupo" / "cases.jsonl"
BOOK_HASH = "5acc083dfc323f73f8383b5a3ffe6a1f4db18a342c4b5163d0e45d9d2e028b67"
CASES_HASH = "649e33063266621730719178947f0cd989cee2c3bc8b755867dba9906c530b8e"


class Pair(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_min_length=1)
    id: str
    category: str
    term: str = Field(max_length=24)
    anchor: str
    before: str
    evidence: list[str] = Field(min_length=1, max_length=3)
    later: str | None
    question: str = Field(max_length=200)
    reference: str


@dataclass(frozen=True)
class Trial:
    pair: Pair
    phase: str
    cursor: int
    selection: Span
    expected: tuple[tuple[int, int], ...]


def load_pairs():
    data = CASES.read_text(encoding="utf8")
    if sha256(data.encode()).hexdigest() != CASES_HASH:
        raise ValueError("The frozen v1 annotations have changed")
    pairs = [Pair.model_validate_json(line) for line in data.splitlines()]
    if len({p.id for p in pairs}) != len(pairs):
        raise ValueError("Duplicate question ID")
    return pairs


def locate(text, pairs):
    starts = [m.start() for m in HEADING.finditer(text)] + [len(text)]

    @cache
    def paragraphs(chapter):
        if not 1 <= chapter < len(starts):
            raise ValueError(f"Invalid chapter {chapter}")
        return [
            (m.start(), m.end())
            for m in re.compile(r"[^\s\n](?:[^\n]*[^\s\n])?").finditer(
                text, starts[chapter - 1], starts[chapter]
            )
        ]

    def span(code):
        chapter, index = map(int, code.split("."))
        if index <= 0 or index >= len(paragraphs(chapter)):
            raise ValueError(f"Invalid paragraph {code}")
        return paragraphs(chapter)[index]

    def stop(code):
        # Include the line break so a complete paragraph is available to the reader.
        end = span(code)[1]
        newline = text.find("\n", end)
        return len(text) if newline < 0 else newline + 1

    trials = []
    for pair in pairs:
        expected = tuple(map(span, pair.evidence))
        before, after = stop(pair.before), stop(pair.evidence[-1])
        if tuple(sorted(set(expected))) != expected or expected[-1][0] < before:
            raise ValueError(f"{pair.id}: invalid evidence order or no new evidence")
        points = [("before", before, pair.anchor), ("after", after, pair.anchor)]
        if pair.later:
            distance = int(pair.later.split(".")[0]) - int(pair.evidence[-1].split(".")[0])
            if distance < 100:
                raise ValueError(f"{pair.id}: expected a gap of 100 chapters or more")
            points.append(("later", stop(pair.later), pair.later))
        for phase, cursor, anchor in points:
            pos = text.find(pair.term, *span(anchor))
            if pos < 0 or pos + len(pair.term) > cursor or re.search(r"\s", pair.term):
                raise ValueError(f"{pair.id}: invalid anchor {anchor} at {phase}")
            selection = Span(pos, pos + len(pair.term))
            gold = () if phase == "before" else expected
            trials.append(Trial(pair, phase, cursor, selection, gold))
    return sorted(trials, key=lambda trial: trial.cursor)


def outcome(trial, response):
    """Separate answering at all from citing the correct, complete evidence."""
    spans = {(item["start"], item["end"]) for item in response["items"]}
    if (response["status"] == "INSUFFICIENT") != (not spans):
        raise ValueError("Inconsistent answer status and citations")
    if not trial.expected:
        return "false_answer" if spans else "correct_refusal"
    if not spans:
        return "false_refusal"
    if not spans.issuperset(trial.expected):
        return "missing_evidence"
    if spans.difference(trial.expected):
        return "extra_evidence"
    return "exact"


def diagnose(agent, trial, result):
    """Replay only plain single-step searches, after the response is frozen."""
    if not trial.expected:
        return None
    if result["intent"] != "search":
        return result["intent"]
    steps = result["steps"]
    if len(steps) != 1 or steps[0]["tool"] != "search":
        return "other_plan"
    tools = agent.tools(result["book_id"], result["revision"], trial.selection)
    candidates = set(tools.search(trial.pair.question))
    if len(candidates) != len(steps[0]["ids"]):
        raise RuntimeError("Candidate replay diverged")
    missing = set(trial.expected) - candidates
    if not missing:
        return "in_pool"
    text = tools.prefix.text
    for a, b in missing:
        newline = text.find("\n", b)
        if (a, b) not in search_passages(text, a, newline + 1 if newline >= 0 else len(text)):
            return "segment"
    return "retrieval"


async def evaluate(store, text, trials, *, direct=False):
    key = store.add("novel.txt", text.encode())["id"]
    agent = RecallAgent(store) if direct else ReadingAgent(store)
    rows = []
    for cursor, group in groupby(trials, key=lambda trial: trial.cursor):
        revision = advance(store, key, cursor)
        for trial in group:
            anchor = None if direct else trial.selection
            result = await agent.run(key, revision, anchor, trial.pair.question)
            if (result["book_id"], result["revision"], result["cursor"]) != (key, revision, cursor):
                raise RuntimeError(f"{trial.pair.id}: wrong snapshot")
            for item in result["items"]:
                a, b = item["start"], item["end"]
                if not 0 <= a < b <= cursor or text[a:b] != item["text"]:
                    raise RuntimeError(f"{trial.pair.id}: invalid or out-of-bounds citation")
            rows.append(
                {
                    "id": trial.pair.id,
                    "phase": trial.phase,
                    "selection": [anchor.start, anchor.end] if anchor else None,
                    "expected": trial.expected,
                    "outcome": outcome(trial, result),
                    "diagnostic": None if direct else diagnose(agent, trial, result),
                    **({"coverage": agent.coverage(trial.expected)} if direct else {}),
                    "actual": {k: v for k, v in result.items() if k != "book_id"},
                }
            )
    return rows


def summarize(rows):
    def rate(count, total):
        return {"count": count, "total": total, "percent": round(100 * count / total, 3)}

    counts = recall_summary(rows)
    for phase in ("before", "after", "later"):
        group = [row for row in rows if row["phase"] == phase]
        results = Counter(r["outcome"] for r in group)
        if phase == "before":
            counts[phase] = {"false_answer": rate(results["false_answer"], len(group))}
        else:
            counts[phase] = {
                k: rate(results[k], len(group))
                for k in ("false_refusal", "missing_evidence", "extra_evidence", "exact")
            }
            # A retrieval hit requires every gold span, even for multi-paragraph
            # answers. Report routing misses separately from plain search misses.
            diagnostics = Counter(r.get("diagnostic") for r in group)
            searches = sum(diagnostics[k] for k in ("in_pool", "retrieval", "segment"))
            if searches:
                counts[phase]["candidate_coverage"] = rate(diagnostics["in_pool"], len(group))
                counts[phase]["search_coverage"] = rate(diagnostics["in_pool"], searches)
    refused = {r["id"] for r in rows if r["outcome"] == "correct_refusal"}
    positives = [r for r in rows if r["phase"] == "after"]
    counts["correct_refusal_then_answer"] = rate(
        sum(r["id"] in refused and r["outcome"] != "false_refusal" for r in positives),
        len(positives),
    )
    counts["correct_refusal_then_exact"] = rate(
        sum(r["id"] in refused and r["outcome"] == "exact" for r in positives),
        len(positives),
    )
    later_ids = {r["id"] for r in rows if r["phase"] == "later"}
    if later_ids:
        cohort = [r for r in positives if r["id"] in later_ids]
        counts["after_same_questions_as_later"] = dict(Counter(r["outcome"] for r in cohort))
    primary_answers = [r for r in rows if r["phase"] != "later" and r["actual"]["items"]]
    if primary_answers:
        counts["primary_answers_missing_support"] = rate(
            sum(r["outcome"] in {"false_answer", "missing_evidence"} for r in primary_answers),
            len(primary_answers),
        )
    counts["verified_citations"] = sum(len(r["actual"]["items"]) for r in rows)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("novel", type=Path, help="Local UTF-8 edition")
    parser.add_argument("--direct", action="store_true", help="Ask without passing a selection")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    filename = "doupo-direct-rules.json" if args.direct else "doupo-rules.json"
    args.output = args.output or ROOT / ".cache" / filename
    if args.output.resolve() in {args.novel.resolve(), CASES.resolve()}:
        parser.error("Use a separate report file")
    text = decode(args.novel.read_bytes())
    if sha256(text.encode()).hexdigest() != BOOK_HASH:
        parser.error("Book edition mismatch. Expected the v1 normalized UTF-8 text.")
    pairs = load_pairs()
    trials = locate(text, pairs)
    cache_dir = ROOT / ".cache"
    cache_dir.mkdir(exist_ok=True)
    print(f"Running {len(trials)} trials against {len(text)} characters", flush=True)
    with TemporaryDirectory(dir=cache_dir) as folder:
        store = Store(Path(folder), "eval-rules")
        try:
            rows = asyncio.run(evaluate(store, text, trials, direct=args.direct))
        finally:
            store.db.close()
    report = {
        "engine": "rules",
        **({"direct": True} if args.direct else {}),
        "book_sha256": BOOK_HASH,
        "cases_sha256": CASES_HASH,
        "backend_sha256": {
            p.name: sha256(p.read_text(encoding="utf8").encode()).hexdigest()
            for p in sorted((ROOT / "backend").glob("*.py"))
        },
        "summary": summarize(rows),
        "pairs": [pair.model_dump() for pair in pairs],
        "results": rows,
    }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    print(args.output)


if __name__ == "__main__":
    main()
