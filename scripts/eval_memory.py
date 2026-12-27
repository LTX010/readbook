"""Compare local evidence with event recall enabled/disabled on identical reading snapshots."""

import asyncio
import json
import math
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.agent import ReadingAgent
from backend.storage import Store
from scripts.eval_semantic import advance

# Each checkpoint ends at the indicated line. Expected citations use one-based line numbers.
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
            (1, "蓝印章最近一次交给了谁？", [1]),
            (2, "蓝印章最近一次交给了谁？", [1]),
            (3, "蓝印章先后交给了谁？", [1, 3]),
            (4, "蓝印章最近一次交给了谁？", [3]),
            (5, "蓝印章最近一次交给了谁？", [5]),
            (5, "蓝印章先后到了哪些人手里？", [1, 3, 5]),
            (5, "蓝印章现在由谁保管？", []),
            (1, "蓝印章先后交给了谁？", []),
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
            (1, "方澈救下了谁？", []),
            (3, "方澈救下了谁？", []),
            (4, "方澈救下了谁？", [1, 4]),
            (4, "方澈和谁同行？", [2, 4]),
            (5, "方澈救下了谁？", []),
            (3, "方澈和谁同行？", []),
            (3, "野鹤救下了谁？", [1]),
        ],
    ),
    (
        ["迟川的笔名是寒柳。", "寒柳把画册交给祁阳。", "陈盈的笔名是寒柳。"],
        [
            (1, "迟川把画册交给谁？", []),
            (2, "迟川把画册交给谁？", [1, 2]),
            (2, "迟川把账本交给谁？", []),
            (3, "迟川把画册交给谁？", []),
        ],
    ),
]


async def measure(store):
    scores = {mode: Counter() for mode in ("off", "on")}
    times = {mode: [] for mode in scores}
    agents = {mode: ReadingAgent(store, use_memory=mode == "on") for mode in scores}
    for lines, checks in STORIES:
        text = "\n".join(lines)
        key = store.add("sample.txt", text.encode())["id"]
        spans = []
        start = 0
        for line in lines:
            spans.append((start, start + len(line)))
            start += len(line) + 1
        for checkpoint, question, expected in checks:
            cursor = spans[checkpoint - 1][1]
            revision = advance(store, key, cursor)
            gold = [spans[i - 1] for i in expected]
            for mode, agent in agents.items():
                result = await agent.run(key, revision, None, question)
                actual = [(q["start"], q["end"]) for q in result["items"]]
                stats = scores[mode]
                stats["total"] += 1
                stats["answerable"] += bool(gold)
                stats["complete"] += bool(gold) and actual == gold
                stats["false_associations"] += bool(set(actual) - set(gold))
                stats["wrong_accepts"] += not gold and bool(actual)
                stats["out_of_bounds"] += sum(not 0 <= a < b <= cursor for a, b in actual)
                # Time repeated queries after both the book and this route have warmed up.
                for _ in range(5):
                    start = perf_counter()
                    await agent.run(key, revision, None, question)
                    times[mode].append((perf_counter() - start) * 1000)
    for mode, samples in times.items():
        scores[mode]["p95_ms"] = round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 4)
    return scores


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        db = Store(Path(tmp), "eval-rules")
        try:
            print(json.dumps(asyncio.run(measure(db)), indent=2))
        finally:
            db.db.close()
