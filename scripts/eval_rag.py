"""Paired, opt-in retrieval experiments. Production Agent defaults stay unchanged."""

import argparse
import asyncio
import json
import sys
from collections import Counter
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agent import ReadingAgent, ReadingTools, Span
from backend.planning import MAX_CHARS, MAX_QUOTES
from backend.storage import Store
from backend.text import decode
from scripts import eval_doupo as novel
from scripts import eval_semantic as semantic
from scripts.rag_vectors import BGE, VisibleVectors

ARMS = ("baseline", "dense", "hybrid", "guarded")


def fuse(sparse, dense):
    """Equal-weight reciprocal rank fusion. Stable ties favor the existing rank."""
    weights = Counter()
    for ranking in (sparse, dense):
        for i, span in enumerate(dict.fromkeys(ranking), 1):
            weights[span] += 1 / (10 + i)
    return sorted(weights, key=weights.get, reverse=True)


class ExperimentTools(ReadingTools):
    def __init__(self, *args, arm, vectors):
        super().__init__(*args)
        self.arm = arm
        self.vectors = vectors

    def focus(self, selection):
        return type(self)(
            self.prefix, selection, self.get_links, self.calls, arm=self.arm, vectors=self.vectors
        )

    def search(self, question, limit=MAX_QUOTES, budget=MAX_CHARS):
        # Unscored relation probes and all other tools retain their original semantics.
        if not question or self.arm == "baseline":
            return super().search(question, limit, budget)
        if self.arm != "dense":
            sparse = super().search(question, limit, budget)
            # Separate diagnostic arm. Do not let nearest neighbours alone
            # turn a completely unsupported search into an answer.
            if self.arm == "guarded" and not sparse:
                return []
        else:
            self.calls.append("search")
        dense = self.vectors.rank(self.prefix, self.term, question, limit)
        order = dense if self.arm == "dense" else fuse(sparse, dense)
        result = []
        for a, b in order:
            if len(result) == limit:
                break
            if b - a <= budget:
                result.append((a, b))
                budget -= b - a
        return result


class ExperimentAgent(ReadingAgent):
    def __init__(self, store, arm, vectors):
        super().__init__(store)
        self.arm, self.vectors = arm, vectors
        self.session = None

    def tools(self, key, revision, selection):
        return ExperimentTools(
            self.store.visible(key, revision),
            selection,
            self.store.relations,
            arm=self.arm,
            vectors=self.vectors,
        )

    def run_local(self, session, intent):
        self.session = session
        return super().run_local(session, intent)


def measurement(agent, key, revision, cursor, result, expected):
    if (result["book_id"], result["revision"], result["cursor"]) != (key, revision, cursor):
        raise RuntimeError("Snapshot mismatch")
    session = agent.session
    text = session.tools.prefix.text
    pool = list(session.spans.values())
    if len(pool) > MAX_QUOTES or sum(b - a for a, b in pool) > MAX_CHARS:
        raise RuntimeError("Evidence budget exceeded")
    if len(text) != cursor or any(not 0 <= a < b <= cursor for a, b in pool):
        raise RuntimeError("Candidate outside prefix")
    for item in result["items"]:
        a, b = item["start"], item["end"]
        if not 0 <= a < b <= cursor or text[a:b] != item["text"]:
            raise RuntimeError("Invalid citation")
    return {
        "answerable": bool(expected),
        "covered": bool(expected) and set(expected).issubset(pool),
        "pool": pool,
        "citations": [(q["start"], q["end"]) for q in result["items"]],
    }


def semantic_outcome(case, text, result):
    issues, _ = semantic.grade(case, text, result)
    if {"out_of_bounds", "quote_mismatch", "forbidden"}.intersection(issues):
        raise RuntimeError(f"{case.id}: unsafe citation")
    if result["fallback"]:
        return "failed"
    if not issues:
        return "exact" if case.answerable else "correct_refusal"
    if not case.answerable:
        return "false_answer"
    return "wrong_quotes" if result["items"] else "false_refusal"


async def compare(store, vectors, key, rev, trial, *, book=None, twin=None, selector=None):
    public = book is not None
    if public:
        selection, question = Span(*trial.selection), trial.question
        expected = [(q.start, q.end) for q in trial.evidence]
        name, category = trial.id, trial.category
    else:
        if selector is not None:
            raise ValueError("No external calls for local novels")
        selection, question = trial.selection, trial.pair.question
        expected = trial.expected
        name, category = trial.pair.id, trial.phase

    rows = []
    modes = [False] if selector else [False, True]
    arms = ("baseline", "hybrid") if selector else ARMS
    for direct in modes:
        for arm in arms:
            anchor = None if direct else selection
            agent = ExperimentAgent(store, arm, vectors)
            start = perf_counter()
            result = await agent.run(key, rev, anchor, question)
            elapsed = perf_counter() - start
            row = measurement(agent, key, rev, trial.cursor, result, expected)
            if selector:
                selector.add(agent.session, trial, row)
            if twin:
                other = ExperimentAgent(store, arm, vectors)
                check = await other.run(*twin, anchor, question)
                if (
                    check != dict(result, book_id=twin[0], revision=twin[1])
                    or agent.session.spans != other.session.spans
                ):
                    raise RuntimeError(f"{name}: changed after suffix replacement")
            outcome = (
                semantic_outcome(trial, book, result) if public else novel.outcome(trial, result)
            )
            row.update(
                id=name,
                category=category,
                direct=direct,
                arm=arm,
                outcome=outcome,
                ms=round(elapsed * 1000, 3),
            )
            rows.append(row)
    return rows


async def evaluate_v2(store, vectors, selector=None):
    books, cases = semantic.load_v2()
    if selector:
        selector.check_dataset(books, cases)
    keys = {k: store.add(k + ".txt", text.encode())["id"] for k, text in books.items()}
    rows = []
    for (name, pos), group in groupby(cases, key=lambda c: (c.book, c.cursor)):
        text, key = books[name], keys[name]
        rev = semantic.advance(store, key, pos)
        alternate = text[:pos] + "……\n尾声\n故事到这里便改了结局。"
        second = store.add("alternate.txt", alternate.encode())["id"]
        twin = (second, semantic.advance(store, second, pos))
        for trial in group:
            rows.extend(
                await compare(
                    store, vectors, key, rev, trial, book=text, twin=twin, selector=selector
                )
            )
    return rows


async def evaluate_novel(store, vectors, path):
    text = decode(path.read_bytes())
    if sha256(text.encode()).hexdigest() != novel.BOOK_HASH:
        raise ValueError("Expected the matching UTF-8 edition")
    key = store.add("novel.txt", text.encode())["id"]
    trials = novel.locate(text, novel.load_pairs())
    rows = []
    for pos, group in groupby(trials, key=lambda t: t.cursor):
        rev = semantic.advance(store, key, pos)
        for trial in group:
            rows.extend(await compare(store, vectors, key, rev, trial))
    return rows


def summarize(rows):
    report = {}
    for direct in (False, True):
        mode = "direct" if direct else "selected"
        baseline = {
            (r["id"], r["category"]): r["outcome"] in {"exact", "correct_refusal"}
            for r in rows
            if r["direct"] == direct and r["arm"] == "baseline"
        }
        for arm in ARMS:
            group = [r for r in rows if r["direct"] == direct and r["arm"] == arm]
            if group:
                outcomes = Counter(r["outcome"] for r in group)
                passed = {
                    (r["id"], r["category"]): r["outcome"] in {"exact", "correct_refusal"}
                    for r in group
                }
                if passed.keys() != baseline.keys() or len(passed) != len(group):
                    raise ValueError("Expected paired trials with unique checkpoints")
                report[f"{mode}-{arm}"] = {
                    "total": len(group),
                    "answerable": sum(r["answerable"] for r in group),
                    "passed": outcomes["exact"] + outcomes["correct_refusal"],
                    "covered": sum(r["covered"] for r in group),
                    "outcomes": dict(outcomes),
                    "wins": sum(passed[k] and not baseline[k] for k in passed),
                    "losses": sum(baseline[k] and not passed[k] for k in passed),
                    "categories": {
                        c: dict(Counter(r["outcome"] for r in group if r["category"] == c))
                        for c in sorted({r["category"] for r in group})
                    },
                }
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model-dir", type=Path, required=True)
    cli.add_argument("--novel", type=Path, help="Local only. Omit to run public V2.")
    cli.add_argument("--cache", type=Path, help="Optional local embedding cache (sensitive)")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if args.output.exists() or (args.cache and args.output.resolve() == args.cache.resolve()):
        cli.error("Choose an unused report file")
    if args.cache:
        args.cache.parent.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    encoder = BGE(args.model_dir, args.cache)
    try:
        with TemporaryDirectory() as folder:
            store = Store(Path(folder), "rag-rules")
            try:
                vectors = VisibleVectors(encoder)
                if args.novel:
                    rows = asyncio.run(evaluate_novel(store, vectors, args.novel))
                else:
                    rows = asyncio.run(evaluate_v2(store, vectors))
            finally:
                store.db.close()
        report = {
            "summary": summarize(rows),
            "results": rows,
            "seconds": round(perf_counter() - start, 2),
            "encoded": encoder.encoded,
            "encoding_seconds": round(encoder.seconds, 2),
        }
    finally:
        encoder.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as file:
        json.dump(report, file, ensure_ascii=False)
    for key, score in report["summary"].items():
        print(key, score["passed"], "/", score["total"], score["outcomes"])


if __name__ == "__main__":
    main()
