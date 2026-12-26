"""Isolate the model selection stage on public V2. No local book input."""

import argparse
import asyncio
import errno
import json
import sys
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.evidence import needs_explanation, select_evidence
from backend.external import load_external_model
from backend.inference import ASK, Answer
from backend.planning import Rejected, chain_evidence, relation_evidence, route
from backend.storage import Store
from scripts.eval_rag import BGE, VisibleVectors, evaluate_v2, semantic_outcome, summarize

PUBLIC_V2 = "783b790446873af2a0482d4e604a34d07c4d3c340e2266f6f6c8372d58cdd1c3"


def checked(session, spans):
    """Apply the same evidence checks as a model answer with a selection."""
    if not spans:
        return []
    intent = route(session.question)
    if intent == "chain":
        return chain_evidence(session, spans)
    if intent == "relations":
        return relation_evidence(session, spans)
    if intent == "search" or (
        intent in {"first", "previous"} and needs_explanation(session.question)
    ):
        return select_evidence(session, spans, model=True)
    return spans


class Selection:
    """Freeze deterministic plans before calling the selector, without gold labels."""

    def __init__(self):
        self.inputs = {}
        self.jobs = []

    @staticmethod
    def check_dataset(books, cases):
        # Pin the normalized public fixtures before creating any outbound payload.
        dataset = [books, [case.model_dump(mode="json") for case in cases]]
        encoded = json.dumps(dataset, sort_keys=True, ensure_ascii=False).encode()
        if sha256(encoded).hexdigest() != PUBLIC_V2:
            raise ValueError("Only the unmodified public V2 suite may use the selector")

    def add(self, session, case, row):
        key, groups = None, {}
        if session.spans:
            payload, groups = session.selection_payload()
            raw = json.dumps([ASK, payload], ensure_ascii=False).encode()
            key = sha256(raw).hexdigest()
            self.inputs[key] = payload
        self.jobs.append((session, case, row, key, groups))

    def score(self, answers):
        for session, case, row, key, groups in self.jobs:
            row["rule_outcome"] = row.pop("outcome")
            row["citations"] = []
            row["request"] = key
            spans = []
            if key:
                if answers.get(key) is None:
                    row["outcome"] = "failed"
                    continue
                answer = Answer.model_validate(answers[key])
                ids = [item.id for item in answer.items]
                if bool(ids) != (answer.status == "EVIDENCE"):
                    row["outcome"] = "invalid"
                    continue
                try:
                    spans = session.select_model(ids, groups)
                except Rejected:
                    row["outcome"] = "invalid"
                    continue
            for prefix, selected in [("", spans), ("checked_", checked(session, spans))]:
                items = session.tools.verify(selected)
                result = {
                    "engine": "model",
                    "status": "EVIDENCE" if items else "INSUFFICIENT",
                    "items": items,
                    "fallback": None,
                }
                row[prefix + "citations"] = [(q["start"], q["end"]) for q in items]
                row[prefix + "outcome"] = semantic_outcome(case, session.tools.prefix.text, result)


@contextmanager
def locked_journal(path, mode):
    """Keep the same file descriptor from the quota check through the last write."""
    with path.open(mode, encoding="utf8") as file:
        file.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt

                # Lock byte zero even on a newly created, empty journal.
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            raise RuntimeError("Journal already in use. Resume after the other run exits.") from exc
        # Closing the descriptor also releases the lock on cancellation or process exit.
        yield file


def read_records(file, model_name=None):
    answers = {}
    for line in file:
        record = json.loads(line)
        if model_name is None:
            model_name = record["model"]
        if record["model"] != model_name:
            raise ValueError("Use the journal for this model")
        answers[record["key"]] = record.get("answer")
    return answers


def recorded(journal, model_name=None):
    with locked_journal(journal, "r") as file:
        return read_records(file, model_name)


async def request(model, inputs, journal):
    """Do not retry billed attempts. A stopped run can resume in the same journal."""
    if len(inputs) > 300:
        raise ValueError("Too many V2 requests")
    errors = Counter()
    journal.parent.mkdir(parents=True, exist_ok=True)
    with locked_journal(journal, "a+") as file:
        answers = read_records(file, model.name)
        todo = [k for k in inputs if k not in answers]
        if len(answers) + len(todo) > 300:
            raise ValueError("Too many V2 requests across revisions")
        print("Unique prompts", len(inputs), "pending", len(todo), flush=True)
        file.seek(0, 2)

        def log(k, **fields):
            print(json.dumps(dict(model=model.name, key=k, **fields)), file=file, flush=True)

        async def one(k):
            log(k)
            try:
                answer = await model.choose(inputs[k])
                answers[k] = Answer.model_validate(answer).model_dump()
                log(k, answer=answers[k])
            except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
                reason = type(exc).__name__
                if isinstance(exc, httpx.HTTPStatusError):
                    reason += str(exc.response.status_code)
                answers[k] = None
                errors[reason] += 1
                log(k, error=reason)

        for i in range(0, len(todo), 2):
            batch = todo[i : i + 2]
            # Do not close the journal while a sibling can still log its response.
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(one(key)) for key in batch]
            for task in tasks:
                task.result()  # Propagate cancellation of an individual request.
            if (i + 2) % 20 == 0 or i == 0:
                print("Recorded", len(answers), "errors", dict(errors), flush=True)
            if sum(errors.values()) >= 6:
                raise RuntimeError(f"Stopped after repeated API errors: {dict(errors)}")
    return {k: answers[k] for k in inputs}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--send-public-v2",
        action="store_true",
        help="Allow up to 300 requests. Default is local journal replay.",
    )
    args = parser.parse_args()
    if args.send_public_v2 and not args.config:
        parser.error("Supply --config when opting in to external inference")
    if args.output.exists() or args.journal.resolve() == args.output.resolve():
        parser.error("Use a separate new output file")
    selection = Selection()
    encoder = BGE(args.model_dir)
    try:
        with TemporaryDirectory() as folder:
            store = Store(Path(folder), "rag-public")
            try:
                rows = await evaluate_v2(store, VisibleVectors(encoder), selection)
            finally:
                store.db.close()
    finally:
        encoder.close()
    if args.send_public_v2:
        model = load_external_model(args.config)
        try:
            answers = await request(model, selection.inputs, args.journal)
        finally:
            await model.close()
    else:
        answers = recorded(args.journal)
        if selection.inputs.keys() - answers.keys():
            parser.error("Journal is incomplete for this revision")
    selection.score(answers)
    filtered = [dict(r, outcome=r.get("checked_outcome", r["outcome"])) for r in rows]
    report = {
        "summary": summarize(rows),
        "results": rows,
        "checked": summarize(filtered),
        "unique_requests": len(selection.inputs),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as file:
        json.dump(report, file)
    for stage in ("summary", "checked"):
        for arm, score in report[stage].items():
            print(stage, arm, score["passed"], "/", score["total"], score["outcomes"])


if __name__ == "__main__":
    asyncio.run(main())
