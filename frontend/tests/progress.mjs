import assert from "node:assert/strict";
import {
  q,
  click,
  wait,
  select,
  line,
  book,
  scrollToRow,
  position,
  restored,
  lastProgress,
} from "./dom.mjs";

export async function mark() {
  const earlier = line("医生留下信。");
  const top = line("另一个林安是木匠。");
  const selected = line("木匠林安打开门。屋里很暗。");
  const sentence = "木匠林安打开门。";
  assert.equal((await book()).cursor, 0);
  scrollToRow(earlier);
  await wait(
    async () => (await book()).view_offset === position(earlier),
    "Saved scroll",
  );
  assert.equal((await book()).cursor, 0);
  // Confirm at the next paragraph before the scroll debounce has elapsed.
  scrollToRow(top);
  select(selected, sentence);
  await click("已读至选区");
  await click("确认已读");
  await wait(
    () => q(".bounds").textContent.includes("第 5 段"),
    "Sentence boundary",
  );
  const saved = await book();
  assert.equal(saved.cursor, position(selected) + sentence.length);
  assert.equal(
    saved.view_offset,
    position(top),
    "confirmation reset the viewport",
  );
}

export async function resume() {
  await wait(() => restored, "Restored paragraph");
  assert.equal(restored.textContent, "另一个林安是木匠。");
  assert.equal(q(".stop").textContent, "木匠林安打开门。");
  const saved = await book();
  await click("目录");
  await click("第 2 章");
  await wait(() => q("h1").textContent === "晴天", "Second chapter");
  await click("标记本页已读");
  await click("取消");
  await lastProgress.response;
  const current = await book();
  assert.equal(current.cursor, saved.cursor);
  assert.equal(current.revision, saved.revision);
  assert.ok(current.view_offset > saved.cursor);
}

export async function reopen() {
  assert.equal(q("h1").textContent, "晴天");
  assert.match(q(".bounds").textContent, /第 1 章.*第 5 段/);
  await click("上一页");
  await wait(() => q("h1").textContent === "归途", "Previous page");
  await click("重置");
  await click("确认回退");
  await wait(() => q(".bounds").textContent.includes("还未设置"), "Reset");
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
