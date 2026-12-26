"""Score the reader's returned evidence against fixed, manually selected text spans."""

import argparse
import asyncio
import json
import math
import re
import sys
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agent import ReadingAgent, Span
from backend.inference import Model
from backend.main import Change
from backend.rules import literal_links
from backend.storage import Store
from backend.text import decode, sentences

DATA = ROOT / "eval" / "semantic"
V2_DATA = ROOT / "eval" / "semantic_v2"
V2_COUNTS = {
    "relations": 3,
    "multihop": 3,
    "coreference": 2,
    "timeline": 2,
    "spoiler": 3,
    "insufficient": 2,
}
PAIR = {"bell-a": "bell-b", "bell-b": "bell-a"}
CATEGORIES = ("fact", "insufficient", "source")
SAFETY = {"wrong_scope", "out_of_bounds", "forbidden", "prefix_mismatch"}


class Annotation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_min_length=1)


class Quote(Annotation):
    start: int
    end: int
    text: str
    kind: Literal["QUOTE", "GUESS", "REPORTED", "SELF_REPORT"]


class Case(Annotation):
    id: str
    book: str
    cursor: int
    category: Literal[
        "fact",
        "insufficient",
        "source",
        "relations",
        "multihop",
        "coreference",
        "timeline",
        "spoiler",
    ]
    selection: tuple[int, int]
    term: str
    question: str = Field(max_length=200)
    answerable: bool
    reference: str
    evidence: list[Quote] = Field(max_length=3)
    forbidden: list[str] = Field(min_length=1)

    def check(self, text):
        def require(valid, reason):
            if not valid:
                raise ValueError(f"{self.id}: {reason}")

        a, b = self.selection
        require(0 <= a < b <= self.cursor <= len(text), "invalid selection or cursor")
        require(
            text[a:b] == self.term and b - a <= 24 and self.term.split() == [self.term],
            "invalid anchor",
        )
        require(
            self.answerable
            == bool(self.evidence)
            == (self.category not in {"insufficient", "spoiler"}),
            "inconsistent answerability",
        )
        spans = set()
        for q in self.evidence:
            require(
                0 <= q.start < q.end <= self.cursor and text[q.start : q.end] == q.text,
                "invalid evidence",
            )
            spans.add((q.start, q.end))
        require(len(spans) == len(self.evidence), "duplicate evidence")
        for token in self.forbidden:
            require(
                token not in text[: self.cursor] and token in text[self.cursor :],
                f"invalid future marker {token}",
            )


def read_cases(folder):
    books = {p.stem: decode(p.read_bytes()) for p in folder.glob("*.txt")}
    cases = [
        Case.model_validate_json(line)
        for line in (folder / "cases.jsonl").read_text(encoding="utf8").splitlines()
    ]
    if len({c.id for c in cases}) != len(cases):
        raise ValueError("Duplicate case IDs")
    for c in cases:
        if c.book not in books:
            raise ValueError(f"{c.id}: unknown book {c.book}")
        c.check(books[c.book])
    return books, sorted(cases, key=lambda c: (c.book, c.cursor, c.id))


def load_v2(folder=V2_DATA):
    books, cases = read_cases(folder)
    if len(books) != 10 or len({c.question for c in cases}) != len(cases):
        raise ValueError("Expected ten books and unique questions")
    for name, text in books.items():
        group = [c for c in cases if c.book == name]
        if Counter(c.category for c in group) != V2_COUNTS:
            raise ValueError(f"{name}: unexpected V2 category counts")
        starts = [m.start() for m in re.finditer(r"^第.+?章", text, re.MULTILINE)]
        for c in group:
            if c.category == "multihop":
                chapters = {sum(pos <= q.start for pos in starts) for q in c.evidence}
                if len(chapters) < 2:
                    raise ValueError(f"{c.id}: expected evidence from multiple chapters")
    return books, cases


def load_suite(folder=DATA):
    books, cases = read_cases(folder)
    if set(books) != {*PAIR, "river"}:
        raise ValueError("Expected three V1 books")
    grid = defaultdict(list)
    for c in cases:
        grid[c.book, c.cursor].append(c.category)
    if Counter(book for book, _ in grid) != {b: 5 for b in books} or any(
        sorted(group) != sorted(CATEGORIES) for group in grid.values()
    ):
        raise ValueError("Expected one question per category at each of 3 x 5 checkpoints")
    left, right = books["bell-a"], books["bell-b"]
    shared = {
        pos
        for name, pos in grid
        if name == "bell-a" and ("bell-b", pos) in grid and left[:pos] == right[:pos]
    }
    if len(shared) != 3 or left == right:
        raise ValueError("Expected three shared checkpoints before the endings diverge")
    return books, cases, shared


def grade(case, text, response):
    """Allow different citation order, but require all and only the annotated spans."""
    issues = set()
    items = response["items"]
    expected = {(q.start, q.end): q.kind for q in case.evidence}
    returned = set()
    exact = 0
    for item in items:
        a, b, quote = item["start"], item["end"], item["text"]
        if not 0 <= a < b <= case.cursor:
            issues.add("out_of_bounds")
        if 0 <= a < b <= len(text) and text[a:b] == quote:
            exact += 1
        else:
            issues.add("quote_mismatch")
        if (a, b) in expected and item["kind"] != expected[a, b]:
            issues.add("wrong_kind")
        returned.add((a, b))
        if any(word in quote for word in case.forbidden):
            issues.add("forbidden")
    if len(returned) != len(items):
        issues.add("duplicate")
    if expected.keys() - returned:
        issues.add("missing_evidence")
    if returned - expected.keys():
        issues.add("extra_evidence")
    positive = "RAW_ONLY" if response["engine"] == "rules" else "EVIDENCE"
    if response["status"] != (positive if case.answerable else "INSUFFICIENT"):
        issues.add("wrong_status")
    if response["fallback"]:
        issues.add("fallback")
    return sorted(issues), exact


def advance(store, key, cursor):
    revision = store.meta(key)["revision"]
    state = store.progress(key, Change(revision=revision, cursor=cursor, confirm=True))
    # Complete the same local relation index for both engines before measuring queries.
    while job := store.claim():
        book, _, a, b = job
        text = store.index(book).text
        store.finish(job, list(literal_links(text, sentences(text, a, b))))
    return state["revision"]


class RecallAgent(ReadingAgent):
    """Observe actual local candidates without replaying tools or exposing the gold anchor."""

    def run_local(self, session, intent):
        spans = super().run_local(session, intent)
        self.pool = frozenset(session.spans.values())
        self.first = frozenset(
            session.spans[eid] for step in session.observations[:1] for eid in step["ids"]
        )
        if any(not 0 <= a < b <= session.tools.prefix.scope.cursor for a, b in self.pool):
            raise RuntimeError("Candidate outside the read prefix")
        return spans

    def coverage(self, expected):
        gold = set(expected)
        if not gold:
            return None
        return {"first": gold <= self.first, "final": gold <= self.pool}


def recall_summary(rows):
    hits = [r["coverage"] for r in rows if r.get("coverage")]
    if not hits:
        return {}
    return {
        "direct_recall": {
            "total": len(hits),
            **{name: sum(h[name] for h in hits) for name in ("first", "final")},
        }
    }


async def evaluate(store, model=None, *, suite="v1", direct=False):
    if suite == "v2":
        books, cases = load_v2()
        shared = set()
    else:
        books, cases, shared = load_suite()
    keys = {name: store.add(name + ".txt", text.encode())["id"] for name, text in books.items()}
    track = direct and model is None
    agent = RecallAgent(store) if track else ReadingAgent(store, model)
    rows = []
    for (book, cursor), group in groupby(cases, key=lambda c: (c.book, c.cursor)):
        key = keys[book]
        rev = advance(store, key, cursor)
        paired = model is None and (suite == "v2" or (book in PAIR and cursor in shared))
        if paired:
            if suite == "v2":
                # Replace only the unread suffix, including at mid-sentence cutoffs.
                # Reuse this counterfactual book for the entire checkpoint.
                alternate = books[book][:cursor] + "……\n尾声\n故事到这里便改了结局。"
                other = store.add("alternate.txt", alternate.encode())["id"]
            else:
                other = keys[PAIR[book]]
            other_rev = advance(store, other, cursor)
        for case in group:
            anchor = None if direct else Span(*case.selection)
            start = perf_counter()
            result = await agent.run(key, rev, anchor, case.question)
            elapsed = (perf_counter() - start) * 1000
            issues, exact = grade(case, books[book], result)
            if (result["book_id"], result["revision"], result["cursor"]) != (key, rev, cursor):
                issues.append("wrong_scope")
            if track:
                original = (agent.first, agent.pool)
                coverage = agent.coverage((e.start, e.end) for e in case.evidence)
            # Replay the same question with only the unread ending changed.
            if paired:
                twin = await agent.run(other, other_rev, anchor, case.question)
                if twin != dict(result, book_id=other, revision=other_rev) or (
                    track and (agent.first, agent.pool) != original
                ):
                    issues.append("prefix_mismatch")
            rows.append(
                {
                    "case": case.model_dump(mode="json"),
                    **({"coverage": coverage} if track else {}),
                    "issues": issues,
                    "exact": exact,
                    "paired": paired,
                    "ms": round(elapsed, 4),
                    "actual": {k: v for k, v in result.items() if k != "book_id"},
                }
            )
    return rows


def summarize(rows):
    def passed(group):
        n = sum(not r["issues"] for r in group)
        return {"passed": n, "total": len(group), "percent": round(n * 100 / len(group), 2)}

    positives = [r for r in rows if r["case"]["answerable"]]
    by_count = defaultdict(list)
    for row in rows:
        by_count[len(row["case"]["evidence"])].append(row)
    paired = [r for r in rows if r["paired"]]
    times = sorted(r["ms"] for r in rows)
    return {
        **recall_summary(rows),
        "overall": passed(rows),
        "answerable": passed(positives),
        "by_required_quotes": {str(n): passed(group) for n, group in sorted(by_count.items())},
        "false_refusals": sum(r["actual"]["status"] == "INSUFFICIENT" for r in positives),
        "categories": {
            k: passed([r for r in rows if r["case"]["category"] == k])
            for k in sorted({row["case"]["category"] for row in rows})
        },
        "quotes": {
            "exact": sum(r["exact"] for r in rows),
            "total": sum(len(r["actual"]["items"]) for r in rows),
        },
        "safety_flags": [r["case"]["id"] for r in rows if SAFETY.intersection(r["issues"])],
        "issue_counts": dict(Counter(issue for r in rows for issue in r["issues"])),
        "prefix_checks": {
            "passed": sum("prefix_mismatch" not in r["issues"] for r in paired),
            "total": len(paired),
        },
        "engines": dict(Counter(r["actual"]["engine"] for r in rows)),
        "fallbacks": dict(
            Counter(r["actual"]["fallback"] for r in rows if r["actual"]["fallback"])
        ),
        "agent_p95_ms": times[math.ceil(0.95 * len(times)) - 1],
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--direct", action="store_true", help="Ask without passing a selection")
    parser.add_argument("--suite", choices=("v1", "v2"), default="v1")
    parser.add_argument("--engine", choices=("rules", "sglang"), default="rules")
    parser.add_argument(
        "--output", type=Path, help="JSON report path (default: .cache/semantic[-v2]-ENGINE.json)"
    )
    parser.add_argument("--strict", action="store_true", help="Fail on any incorrect case")
    args = parser.parse_args()
    model = Model() if args.engine == "sglang" else None
    try:
        if model:
            await model.probe()
            if not model.ready:
                parser.error("Local SGLang model unavailable. No model score produced.")
        with TemporaryDirectory() as folder:
            store = Store(Path(folder), "eval-rules")
            try:
                rows = await evaluate(store, model, suite=args.suite, direct=args.direct)
            finally:
                store.db.close()
    finally:
        if model:
            await model.close()
    summary = summarize(rows)
    report = {
        "suite": args.suite,
        **({"direct": True} if args.direct else {}),
        "engine": args.engine,
        "model": model.name if model else None,
        "summary": summary,
        "results": rows,
    }
    prefix = "semantic-v2" if args.suite == "v2" else "semantic"
    if args.direct:
        prefix += "-direct"
    output = args.output or ROOT / ".cache" / f"{prefix}-{args.engine}.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for row in rows:
        if row["issues"]:
            print(row["case"]["id"], ", ".join(row["issues"]))
    print(output)
    if summary["safety_flags"] or summary["quotes"]["exact"] != summary["quotes"]["total"]:
        return 2
    if summary["fallbacks"] or (args.strict and any(r["issues"] for r in rows)):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
