"""Benchmark only the local storage and agent paths. No GPU, model or network."""

import asyncio
import statistics
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.agent import ReadingAgent
from backend.api.schemas import Change
from backend.reading_agent.contracts import Span
from backend.storage import Store


async def bench(directory):
    db = Store(directory, "bench")
    try:
        line = (
            "陆桥正在码头等船，岸上的人都在向他挥手。海风吹过旧邮局，远处海面上隐约可见一点亮光。\n"
        )
        part = ("第十二章 归来\n" + line * 60)[:2499] + "\n"
        assert len(part) == 2500
        body = ("沈舟。" + part * 2000)[:5000000]
        data = body.encode("utf8")
        timings = []
        for _ in range(3):
            then = perf_counter()
            book = db.add("benchmark.txt", data)
            key = book["id"]
            db.index(key).page(0, 3000, None)
            timings.append(round((perf_counter() - then) * 1000, 1))
        then = perf_counter()
        db.progress(key, Change(revision=0, cursor=len(body), confirm=True))
        print("5,000,000 chars / import + first page (ms):", timings)
        print("queue full prefix (ms):", round((perf_counter() - then) * 1000, 1))
        agent = ReadingAgent(db)
        durations = []
        for n in range(100):
            term = ["陆桥", "沈舟", "陈伯"][n % 3]
            then = perf_counter()
            prefix = db.visible(key, 1)
            pos = prefix.text.rfind(term)
            if pos >= 0:
                anchor = Span(pos, pos + 2)
                agent.tools(key, 1, anchor).mentions()
            durations.append((perf_counter() - then) * 1000)
        print("find + mentions p95 (ms):", round(statistics.quantiles(durations, n=100)[94], 2))
        pos = body.rfind("陆桥")
        r = await agent.run(key, 1, Span(pos, pos + 2), "上一次提到陆桥？")
        assert r["items"] and r["items"][0]["end"] <= len(body)
        print("agent tools:", r["tools"])
    finally:
        db.db.close()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        asyncio.run(bench(Path(folder)))
