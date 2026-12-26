import assert from "node:assert/strict";
import {
  q,
  click,
  wait,
  readingClock,
  line,
  book,
  scrollToRow,
  position,
  restored,
  lastProgress,
} from "./dom.mjs";

export async function autoRead() {
  const clock = readingClock();
  const earlier = line("医生留下信。");
  const top = line("另一个林安是木匠。");
  assert.equal((await book()).cursor, 0);
  scrollToRow(earlier);
  await wait(
    async () => (await book()).view_offset === position(earlier),
    "Saved scroll",
  );
  clock.advance(2500);
  assert.equal(
    (await book()).cursor,
    0,
    "Waiting at chapter start must not grant access",
  );
  scrollToRow(top);
  clock.atEnd();
  await wait(() => q(".bounds").textContent.includes("第 6 段"), "Chapter end");
  const saved = await book();
  assert.equal(
    saved.cursor,
    position(line("白露捡起伞。")) + "白露捡起伞。\n".length,
  );
  assert.equal(saved.view_offset, position(top));
  assert(!q("dialog") && !q(".markLine"));
}

export async function resume() {
  await wait(() => restored, "Restored paragraph");
  assert.equal(restored.textContent, "另一个林安是木匠。");
  assert.match(q(".bounds").textContent, /第 1 章.*第 6 段/);
  const saved = await book();
  await click("目录");
  (await wait(() => q(".toc button:nth-child(2)"), "Chapter 2")).click();
  await wait(() => q("h1").textContent === "晴天", "Second chapter");
  assert(!q("dialog"));
  await lastProgress.response;
  const current = await book();
  assert.equal(current.cursor, saved.cursor);
  assert.equal(current.revision, saved.revision);
  assert.equal(current.view_offset, saved.cursor);
}

export async function reopen() {
  assert.equal(q("h1").textContent, "晴天");
  assert.match(q(".bounds").textContent, /第 1 章.*第 6 段/);
  await click("上一章");
  await wait(() => q("h1").textContent === "归途", "Previous page");
  await click("重置");
  await wait(() => q(".bounds").textContent.includes("暂无已读记录"), "Reset");
  const current = await book();
  assert.equal(current.cursor, 0);
  assert.equal(current.view_offset, 0);
}

export async function exit() {
  Object.defineProperty(document, "visibilityState", { value: "hidden" });
  for (const [row, target, event] of [
    [line("白露捡起伞。"), window, "pagehide"],
    [line("医生留下信。"), document, "visibilitychange"],
  ]) {
    const previous = lastProgress;
    scrollToRow(row);
    target.dispatchEvent(new window.Event(event));
    assert.notEqual(
      lastProgress,
      previous,
      "expected an immediate progress write",
    );
    assert.equal(lastProgress.keepalive, true);
    assert.ok((await lastProgress.response).ok);
    const current = await book();
    assert.equal(current.view_offset, position(row));
    assert.equal(current.cursor, 0);
  }
}

export async function activeTime() {
  const clock = readingClock();
  clock.atEnd();
  clock.advance(750);
  clock.visible(false);
  clock.advance(60000);
  clock.visible(true);
  clock.focus(false);
  clock.advance(60000);
  clock.focus(true);
  await click("目录");
  await wait(() => q("dialog"), "Contents");
  clock.advance(60000);
  q("dialog button").click();
  await wait(() => !q("dialog"), "Close contents");
  clock.advance(1249);
  assert.equal((await book()).cursor, 0);
  clock.advance(1);
  await wait(
    () => q(".readState")?.textContent.includes("已读"),
    "Silent save",
  );
  assert(!q(".readReceipt") && !q("dialog"));
  assert.doesNotMatch(document.body.textContent, /撤销/);
  await click("重置");
  await wait(() => q(".bounds").textContent.includes("暂无已读记录"), "Reset");
  clock.advance(10000);
  assert.equal((await book()).cursor, 0);
  assert(!q("dialog"));
}

export async function skipAhead() {
  const clock = readingClock();
  clock.atEnd();
  clock.advance(1500);
  await click("下一章");
  await wait(() => q("h1").textContent === "晴天", "Next chapter");
  clock.atEnd();
  clock.advance(10000);
  assert.equal((await book()).cursor, 0);
  await click("继续读第 1 章");
  await wait(
    () => q("h1").textContent === "归途",
    "Resume first unread chapter",
  );
  clock.atEnd(false);
  clock.advance(2000, false);
  await click("下一章");
  await wait(() => q("h1").textContent === "晴天", "Sequential read");
  const saved = await book();
  assert.equal(saved.cursor, saved.view_offset);
  assert.equal(saved.revision, 1);
  clock.atEnd();
  await click("问前文");
  const input = await wait(() => q(".question input"), "Question field");
  input.focus();
  clock.advance(6000);
  assert.equal((await book()).revision, 1, "Do not interrupt direct questions");
  input.blur();
  clock.advance(2000);
  await wait(
    () => q(".bounds").textContent.includes("第 2 章"),
    "Last chapter",
  );
  const finished = await book();
  assert.equal(finished.cursor, finished.n_chars);
  await click("上一章");
  await wait(() => q("h1").textContent === "归途", "Revisit");
  clock.atEnd();
  clock.advance(10000);
  assert.equal((await book()).revision, 2);
}

export async function longChapter() {
  const clock = readingClock();
  clock.atEnd();
  clock.advance(6000);
  assert.equal((await book()).cursor, 0);
  assert(q(".prose").textContent.includes("终点"));
  assert.equal(q(".prose p").textContent.length, 4992);
  assert.doesNotMatch(q(".prose").textContent, /到达|归家/);
  assert.equal(q(".pageNav button:last-child").textContent, "下一章");
  clock.advance(3999);
  assert.equal((await book()).cursor, 0);
  clock.advance(1);
  await wait(
    () => q(".bounds").textContent.includes("第 1 章"),
    "Cumulative clock",
  );
  assert.equal((await book()).cursor, 5000);
}

export async function interruptedChapter() {
  const clock = readingClock();
  clock.advance(1200);
  await click("下一章");
  await wait(() => q("h1").textContent === "晴天", "Leave chapter");
  clock.advance(60000);
  await click("上一章");
  await wait(
    () => q("h1").textContent === "归途",
    "Return to unfinished chapter",
  );
  clock.atEnd();
  clock.advance(799);
  assert.equal((await book()).cursor, 0);
  clock.advance(1);
  await wait(
    () => q(".readState")?.textContent.includes("已读"),
    "Resume active time only",
  );
  assert.equal((await book()).revision, 1);
}

export async function partialProgress() {
  assert.equal(q("h1").textContent, "远航");
  assert(!q(".resumeRead"));
  assert.equal(q(".bookProgress").textContent, "全书已读 0.05%");
  const clock = readingClock();
  clock.advance(15000);
  assert.equal((await book()).revision, 1);
  assert.equal(q(".prose p").textContent.slice(0, 2), "🌊");
  await wait(() => q(".prose").textContent.includes("终点"), "Prefetch to end");
  clock.atEnd();
  await wait(
    () => q(".readState")?.textContent.includes("已读"),
    "Long chapter read",
  );
  assert.equal((await book()).revision, 2);
}

export async function restoreBeforeMark() {
  const clock = readingClock();
  clock.advance(11000);
  assert.equal((await book()).cursor, 0);
  await click("目录");
  (await wait(() => q(".toc button:nth-child(2)"), "Chapter 2")).click();
  await wait(() => q("h1").textContent === "到达", "Jump ahead");
  clock.atEnd();
  // The first chapter already has enough active time. The previous chapter's
  // end geometry must not be reused when restoring the top of the long one.
  window.scrollTo = () => {
    q(".prose").getBoundingClientRect = () => ({ height: 3200, bottom: 3400 });
  };
  await click("上一章");
  await wait(() => q("h1").textContent === "长路", "Return to long chapter");
  await lastProgress.response;
  assert.equal((await book()).cursor, 0, "Still at the top of chapter 1");
  clock.atEnd();
  await wait(async () => (await book()).cursor === 5000, "Actual page end");
}

export const retryAutoSave = () => transientSave("stay");
export const cancelAutoSaveRetry = () => transientSave("jump");
export const nextOnSaveFailure = () => transientSave("next");

async function transientSave(action) {
  const clock = readingClock();
  const send = globalThis.fetch;
  let attempts = 0;
  globalThis.fetch = (url, init) => {
    if (
      url.endsWith("/progress") &&
      init?.method === "PATCH" &&
      JSON.parse(init.body).auto_chapter &&
      ++attempts === 1
    ) {
      const error = Response.json(
        { code: "STORAGE_UNAVAILABLE" },
        { status: 503 },
      );
      return action === "next"
        ? new Promise((resolve) => setTimeout(() => resolve(error), 80))
        : Promise.resolve(error);
    }
    return send(url, init);
  };
  if (action === "next") {
    clock.advance(2500, false);
    await click("下一章");
    await wait(
      () => q("h1").textContent === "晴天",
      "Navigate after failed save",
    );
    assert.match(q(".resumeRead").textContent, /第 1 章/);
    clock.atEnd();
    clock.advance(6000);
    assert.equal((await book()).cursor, 0);
    assert.equal(attempts, 1);
    return;
  }
  clock.atEnd();
  clock.advance(2500);
  await wait(() => attempts === 1, "Transient write failure");
  assert.equal((await book()).cursor, 0);
  if (action === "jump") {
    await click("目录");
    (await wait(() => q(".toc button:nth-child(2)"), "Chapter 2")).click();
    await wait(() => q("h1").textContent === "晴天", "Jump to chapter two");
    await new Promise((resolve) => setTimeout(resolve, 1000));
    assert.equal(attempts, 1);
    assert.equal((await book()).cursor, 0);
    return;
  }
  await wait(async () => (await book()).revision === 1, "Retry at chapter end");
  clock.atEnd();
  clock.advance(4000);
  assert.equal(attempts, 2);
  assert.equal((await book()).revision, 1);
}
