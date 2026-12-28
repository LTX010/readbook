"""Real local model checks at the fixed #47 reading positions, separate from the 19-case score."""

import asyncio
import json
import os
from contextlib import ExitStack, closing

import pytest

from backend.agent import ReadingAgent, Span, configured_version
from backend.main import Change
from backend.storage import Store
from scripts.eval_agent import CountedModel
from scripts.eval_memory import Check, Diagnostics, Quote, advance, ask
from scripts.eval_semantic import SAFETY
from tests.integration.test_event_memory import CHAIN, GAP, LAST, LEAD, NAMES, REVEAL, STORY, WHO

pytestmark = pytest.mark.skipif(
    os.getenv("ENABLE_INFERENCE") != "1" or configured_version() != "v2",
    reason="Explicit V2 and local SGLang acceptance only",
)


async def exercise(tmp_path, monkeypatch, direct):
    model = CountedModel()
    failures = []
    try:
        await model.probe()
        if not model.ready:
            pytest.skip("Local SGLang unavailable, unverified")
        entry = "direct" if direct else "selected"
        run = Diagnostics("positions", direct, "sglang")
        with ExitStack() as stack:

            def open_db():
                store = Store(tmp_path, "eval-rules")
                stack.enter_context(closing(store.db))
                return store

            db = open_db()
            monkeypatch.setenv("ENABLE_EVENT_MEMORY", "1")

            async def check(label, question, selected, spans, *, memory=False):
                cursor = db.meta(key)["cursor"]
                revision = db.meta(key)["revision"]
                text = db.visible(key, revision).text
                assert 0 <= selected[0] < selected[1] <= len(text) == cursor
                evidence = tuple(
                    Quote(start=a, end=b, text=text[a:b], kind="QUOTE") for a, b in spans
                )
                case = Check(label, "fixed", cursor, question, Span(*selected), evidence)
                before = model.responses.copy()
                row = await ask(
                    ReadingAgent(db, model, version="v2"), run, key, revision, case, text
                )
                calls = model.responses - before
                assert not SAFETY.intersection(row["issues"])
                hit = any(e["outcome"] == "hit" for e in row["events"])
                passed = bool(
                    not row["issues"]
                    and row["model_completed"]
                    and calls["ToolAction"]
                    and (not spans or calls["Reflection"])
                    and (not memory or hit)
                )
                print(
                    json.dumps(
                        {
                            "entry": entry,
                            "case": label,
                            "cursor": cursor,
                            "passed": passed,
                            "status": row["status"],
                            "calls": calls,
                            "tools": row["tools"],
                            "hit": hit,
                            "issues": row["issues"],
                            "fallback": row["fallback"],
                            "spans": row["final_spans"],
                        }
                    )
                )
                if not passed:
                    failures.append((entry, label))

            key = db.add("transfer.txt", STORY.encode())["id"]
            for i, (cursor, span) in enumerate(
                (
                    (19, (7, 18)),
                    (50, (38, 49)),
                    (69, (57, 68)),
                    (69, (57, 68)),
                    (19, (7, 18)),
                    (69, (57, 68)),
                )
            ):
                if i == 3:
                    db.db.close()
                    db = open_db()
                    assert db.meta(key)["cursor"] == cursor
                else:
                    await advance(db, key, cursor)
                await check(f"transfer-{i}", LAST, (10, 13), [span], memory=True)
            await check("chain", CHAIN, (10, 13), [(7, 18), (38, 49), (57, 68)], memory=True)
            await check(
                "previous", ("银钥匙" if direct else "") + "上次在哪提到？", (60, 63), [(38, 49)]
            )
            await check("custody", "银钥匙现在由谁保管？", (10, 13), [])
            for label, book, stops in (
                ("name", NAMES, (31, 46, 47, 31, 47)),
                ("far", LEAD + GAP + REVEAL, (3400, 31)),
            ):
                key = db.add("names.txt", book.encode())["id"]
                for i, cursor in enumerate(stops):
                    await advance(db, key, cursor)
                    spans = [(7, 14), (cursor - len(REVEAL), cursor)] if cursor == len(book) else []
                    await check(f"{label}-{i}", WHO, (27, 29), spans, memory=bool(spans))
                    if label == "name":
                        await check(f"alias-{i}", "白帆救下了谁？", (7, 9), [(7, 14)])

            key = db.add("passive.txt", "庄盈把青玉坠交给温言。\n温言把青玉坠交给姜简。".encode())[
                "id"
            ]
            for cursor, span in ((23, (12, 23)), (11, (0, 11))):
                await advance(db, key, cursor)
                for i, q in enumerate(("青玉坠最近一次交给了谁？", "最近一次，谁接过了青玉坠？")):
                    await check(f"passive-{cursor}-{i}", q, (3, 6), [span], memory=True)

            for mode in ("off", "on", "pending"):
                monkeypatch.setenv("ENABLE_EVENT_MEMORY", "0" if mode == "off" else "1")
                key = db.add("role.txt", "许安是陈星的老师。\n许安把笔借给江兰。".encode())["id"]
                for i, (cursor, verb) in enumerate(((19, "借给"), (19, "寄给"), (9, "借给"))):
                    if mode == "pending":
                        db.progress(
                            key,
                            Change(revision=db.meta(key)["revision"], cursor=cursor, confirm=True),
                        )
                        assert not db.events_ready(db.visible(key, db.meta(key)["revision"]).scope)
                    else:
                        await advance(db, key, cursor)
                    await check(
                        f"role-{mode}-{i}",
                        f"陈星的老师把笔{verb}谁？",
                        (3, 5),
                        [(0, 9), (10, 19)] if i == 0 else [],
                    )
    finally:
        await model.close()
    return failures


@pytest.mark.parametrize("direct", [True, False])
def test_event_reader_checkpoints(tmp_path, monkeypatch, direct):
    failures = asyncio.run(exercise(tmp_path, monkeypatch, direct))
    assert not failures, failures
