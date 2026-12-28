"""Benchmark long-text reading in Chrome against a disposable local reader."""

import asyncio
import json
import math
import os
import platform
import socket
import sqlite3
import statistics
import sys
from contextlib import asynccontextmanager, closing
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.api.schemas import Change
from backend.main import create_app
from backend.reading_agent.memory.extract import literal_links
from backend.text import sentences

BOOK_NAME = "long-text"
SIZE = 5_000_000
COMMON = ("陆桥", "苏禾", "柳云", "钟平")
RARE = ("沈舟", "简雨", "易帆")
ABSENT = ("陈伯", "姚青", "贾敏")
OPENING = "沈舟在渡口画了一只船。🌊"
ENDING = "船上的客人摘下帽子，原来他才是雾岛的守灯人。"
EDGE = "陆桥把信交给苏禾。"


def make_text():
    """Each chapter is 2500 code points, except the long/short pair in the middle."""
    parts = []
    for n in range(1, 2001):
        title = f"第{n}章 航程{n}\n"
        head = {1: OPENING, 801: "简雨来借船。", 1950: "易帆系好缆绳。"}.get(n, "")
        tail = ENDING if n == 2000 else f"第{n}盏灯亮了。"
        if n == 1000:
            parts.append(title + "海" * (4198 - len(title)) + "。\n")
            continue
        length = 800 if n == 1001 else 2500
        line = COMMON[n % len(COMMON)] + "正在码头等船，海风吹过旧邮局，远处的灯忽明忽暗。\n"
        intro = title + (head + "\n" if head else "")
        end = "\n" + EDGE + "\n" + tail + "\n"
        body = (line * 100)[: length - len(intro) - len(end)]
        parts.append(intro + body + end)
    text = "".join(parts)
    assert len(text) == SIZE
    assert all(text.count(name) == 1 for name in RARE)
    assert all(name not in text for name in ABSENT)
    return text


# Measure inside Chrome, excluding Playwright transport and keyboard entry.
# Wait one more animation frame after a matching result enters the viewport.
TIMER = """
function timeUntil(ready) {
  const start = performance.now();
  window.readerElapsedMs = null;
  function frame() {
    const rect = ready()?.getBoundingClientRect();
    if (!rect?.height || rect.bottom <= 0 || rect.top >= innerHeight)
      return requestAnimationFrame(frame);
    requestAnimationFrame(() => { window.readerElapsedMs = performance.now() - start; });
  }
  requestAnimationFrame(frame);
}
document.addEventListener('change', e => {
  if (e.target.type === 'file') timeUntil(() => document.querySelector('.prose p'));
}, true);
document.addEventListener('submit', e => {
  if (!e.target.matches('.find')) return;
  const term = e.target.querySelector('input').value;
  timeUntil(() => {
    const hit = document.querySelector('.results .excerpt mark');
    if (hit?.textContent === term) return hit;
    const notice = document.querySelector('.find + .notice');
    if (notice?.textContent.includes('未找到')) return notice;
  });
}, true);
"""


@asynccontextmanager
async def reader(browser, directory):
    app = create_app(directory, samples=False)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Server stopped during startup")
                    await asyncio.sleep(0.02)
            context = await browser.new_context(
                base_url=url, viewport={"width": 1440, "height": 900}
            )
            try:
                page = await context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.add_init_script(TIMER)
                await page.goto("/")
                yield page, app.state.store
                assert not errors, errors
            finally:
                await context.close()
        finally:
            server.should_exit = True
            await task


async def elapsed(page):
    handle = await page.wait_for_function(
        "() => window.readerElapsedMs > 0 && window.readerElapsedMs", timeout=15000
    )
    return round(await handle.json_value(), 2)


async def click(page, name):
    await page.get_by_role("button", name=name, exact=True).first.click()


async def jump(page, chapter):
    await click(page, "目录")
    await page.get_by_label("搜索章名或输入章号").fill(str(chapter))
    await click(page, "跳转")
    await expect(page.locator("h1")).to_have_text(f"航程{chapter}")


async def finish_chapter(page, chapter):
    await page.locator(".pageNav").scroll_into_view_if_needed()
    await expect(page.locator(".bounds")).to_contain_text(f"已读至第 {chapter} 章", timeout=15000)


async def find(page, name, *, missing=False):
    field = page.get_by_label("查找已读原文")
    await field.fill(name)
    await field.press("Enter")
    ms = await elapsed(page)
    if missing:
        await expect(page.locator(".find + .notice")).to_contain_text("未找到")
    else:
        await expect(page.locator(".results .excerpt mark").first).to_have_text(name)
    return ms


async def import_txt(page, source, store):
    await expect(page.locator(".empty")).to_be_visible()
    await click(page, "导入 TXT")
    async with page.expect_file_chooser() as chooser:
        await page.locator("dialog .drop").click()
    await (await chooser.value).set_files(source)
    ms = await elapsed(page)
    await expect(page.locator(".prose p").first).to_have_text(OPENING)
    (book,) = store.books()
    assert (book["n_chars"], book["chapter_count"], book["cursor"]) == (SIZE, 2000, 0)
    assert store.analysis(book["id"], 0)["total"] == 0
    return ms, book["id"]


def hold_extraction(store):
    # Reserve a real in-flight write before the worker can finish the queue
    # during the 100 queries. Deliver its result after restart and deletion.
    while job := store.claim():
        key, _, a, b = job[:4]
        text = store.index(key).text
        edges = list(literal_links(text, sentences(text, a, b)))
        if edges:
            return job, edges
        store.finish(job, [])
    raise AssertionError("No pending extraction with evidence for the late-write check")


async def exercise(page, store, key, text):
    await finish_chapter(page, 1)
    await jump(page, 1000)
    whole = text.split("第1000章 航程1000\n")[1].split("\n", 1)[0]
    await expect(page.locator(".prose p")).to_have_text(whole)
    await expect(page.locator(".pageNav button").last).to_have_text("下一章")
    await jump(page, 2000)
    await expect(page.locator(".prose p").last).to_have_text(ENDING)
    await find(page, "守灯人", missing=True)
    assert store.meta(key)["cursor"] == 2500
    # Seed the intervening 1,998 chapters for the full-prefix timing run.
    # The UI must never grant this range merely because we jumped to the end.
    await expect(page.locator(".resumeRead")).to_contain_text("第 2 章")
    store.progress(
        key, Change(revision=store.meta(key)["revision"], cursor=SIZE - 2500, confirm=True)
    )
    await page.reload()
    await expect(page.locator("h1")).to_have_text("航程2000")
    await finish_chapter(page, 2000)
    meta = store.meta(key)
    assert meta["cursor"] == SIZE
    before = store.analysis(key, meta["revision"])
    assert before["total"] > before["done"]
    delayed = hold_extraction(store)
    await find(page, "守灯人")
    await page.locator(".excerpt").first.click()
    await expect(page.locator(".original")).to_contain_text(ENDING)
    await click(page, "关闭")
    samples = {"common": [], "rare": [], "absent": []}
    # Fixed interleaving prevents a stale result for the previous term from matching.
    for _ in range(10):
        for idx, name in enumerate(COMMON):
            samples["common"].append(await find(page, name))
            if idx < len(RARE):
                samples["rare"].append(await find(page, RARE[idx]))
                await expect(page.locator(".results")).to_contain_text("此前未找到相同写法")
                samples["absent"].append(await find(page, ABSENT[idx], missing=True))
    await find(page, "沈舟")
    await click(page, "问前文")
    await click(page, "第一次出现在哪里？")
    await expect(page.locator(".excerpt").first).to_contain_text(OPENING)
    await page.locator(".excerpt").first.click()
    await expect(page.locator("dialog h2")).to_have_text("第 1 章 · 第 2 段")
    await expect(page.locator(".original mark")).to_have_text(OPENING)
    await click(page, "关闭")
    assert store.index(key).text == text
    after = store.analysis(key, meta["revision"])
    assert 0 < after["done"] < after["total"] and after["failed"] == 0
    assert after["done"] > before["done"], "Expected concurrent extraction during queries"
    return {"queries_ms": samples, "queue_before": before, "queue_after": after}, delayed


def counts(db):
    return {
        name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
        for name in ("books", "originals", "jobs", "facts")
    }


async def remove(page, store, key, saved, delayed):
    await expect(page.locator("h1")).to_have_text("航程2000")
    await expect(page.locator(".bounds")).to_contain_text("已读至第 2000 章")
    current = store.meta(key)
    resumed = {field: current[field] for field in ("cursor", "revision", "view_offset")}
    assert resumed == saved
    assert SIZE - 2500 <= current["view_offset"] < SIZE
    assert store.analysis(key, current["revision"])["done"] > 0
    await find(page, "陆桥")
    await click(page, "关系")
    await expect(page.locator(".edge").first).to_contain_text("苏禾")
    await page.locator(".edge").first.click()
    await expect(page.locator(".original mark")).to_have_text(EDGE)
    await click(page, "关闭")

    job, edges = delayed
    assert job[:2] == (key, saved["revision"]) and edges
    before = counts(store.db)
    assert all(before.values()), before
    await click(page, "书架")
    await click(page, f"移除{BOOK_NAME}")
    await click(page, "确认移除")
    await expect(page.locator(".empty")).to_be_visible()
    assert not any(counts(store.db).values())
    store.finish(job, edges)
    assert store.cached_id is None and store.cached_text is None
    after = counts(store.db)
    assert not any(after.values()), after
    assert not store.db.execute("PRAGMA foreign_key_check").fetchall()
    base = "/api/books/" + key
    rev = saved["revision"]
    unavailable = []
    for path in (
        "/page",
        "/contents",
        f"/analysis?revision={rev}",
        f"/source?revision={rev}&start=0&end=1",
    ):
        response = await page.request.get(base + path)
        assert response.status == 404 and (await response.json())["code"] == "BOOK_NOT_FOUND"
        unavailable.append(path.split("?")[0])
    anchor = {"selection": {"start": 0, "end": 1}}
    for path, data in {
        "/mentions": anchor,
        "/relations": anchor,
        "/ask": {**anchor, "question": "第一次出现在哪里？"},
        "/find": {"term": "沈舟"},
        "/analysis/retry": {},
    }.items():
        response = await page.request.post(base + path, data={"revision": rev, **data})
        assert response.status == 404 and (await response.json())["code"] == "BOOK_NOT_FOUND"
        unavailable.append(path)
    assert await (await page.request.get("/api/books")).json() == []
    return {
        "restored": resumed,
        "before_delete": before,
        "after_late_write": after,
        "late_edges": len(edges),
        "deleted_book_404": unavailable,
    }


def p95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


async def main():
    os.environ["ENABLE_INFERENCE"] = "0"
    if not __debug__:
        raise RuntimeError("Assertions required, run without -O")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("Build the frontend first")
    text = make_text()
    imports = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        report = {
            "chrome": browser.version,
            "playwright": version("playwright"),
            "python": platform.python_version(),
            "system": platform.system() + " " + platform.machine(),
            "chars": len(text),
            "bytes": len(text.encode()),
            "imports_ms": imports,
        }
        for i in range(3):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                source = folder / f"{BOOK_NAME}.txt"
                source.write_bytes(text.encode())
                async with reader(browser, folder) as (page, store):
                    ms, key = await import_txt(page, source, store)
                    imports.append(ms)
                    print(f"Import {i + 1}: {ms} ms", flush=True)
                    if i < 2:
                        continue
                    timings, delayed = await exercise(page, store, key, text)
                    report.update(timings)
                    meta = store.meta(key)
                    saved = {field: meta[field] for field in ("cursor", "revision", "view_offset")}
                async with reader(browser, folder) as (page, store):
                    report.update(await remove(page, store, key, saved, delayed))
                with closing(sqlite3.connect(folder / "reader.sqlite")) as db:
                    assert not any(counts(db).values())
                assert source.read_bytes() == text.encode()
                report["source_unchanged"] = True
        await browser.close()
    samples = report["queries_ms"]
    all_times = [ms for group in samples.values() for ms in group]
    assert len(all_times) == 100
    report.update(
        import_median_ms=statistics.median(imports),
        import_max_ms=max(imports),
        p95_ms={name: p95(times) for name, times in {**samples, "overall": all_times}.items()},
    )
    out = ROOT / ".cache" / "bench_long_text.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print({k: v for k, v in report.items() if k != "queries_ms"})
    print(out)
    assert max(imports) <= 5000 and p95(all_times) <= 500, "Long-text performance target missed"


if __name__ == "__main__":
    asyncio.run(main())
