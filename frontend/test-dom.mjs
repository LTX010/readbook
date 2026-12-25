import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import fs from "node:fs";
import { setTimeout as delay } from "node:timers/promises";

const origin = process.argv[2];
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const html = fs.readFileSync("./dist/index.html", "utf8");
const dom = new JSDOM(html, { url: origin });
const { window } = dom;
const { document } = window;
const q = (selector) => document.querySelector(selector);
const byText = (text, selector = "button") =>
  [...document.querySelectorAll(selector)].find(
    (el) => el.textContent.trim() === text,
  );
const realFetch = globalThis.fetch;
let lastProgress;
Object.assign(globalThis, {
  window,
  document,
  localStorage: window.localStorage,
  Node: window.Node,
  MutationObserver: window.MutationObserver,
  requestAnimationFrame: (fn) => setTimeout(fn, 5),
  fetch: (url, init) => {
    const response = realFetch(new URL(url, origin), init);
    if (url.endsWith("/progress") && init?.method === "PATCH") {
      lastProgress = { response, keepalive: init.keepalive };
    }
    return response;
  },
});
let restored;
window.HTMLElement.prototype.scrollIntoView = function () {
  restored = this;
};
window.HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
window.HTMLElement.prototype.showPopover = () => {};
window.scrollTo = () => {};
const wait = async (fn, name) => {
  for (let i = 0; i < 150; i++) {
    const result = await fn();
    if (result) return result;
    await delay(20);
  }
  throw Error("Missing " + name + " " + document.body.textContent.slice(-500));
};
const click = async (text) => (await wait(() => byText(text), text)).click();
async function agent() {
  assert.equal(q("h1").textContent, "迟到的信");
  await click("标记本页已读");
  await click("确认已读");
  await wait(
    () => q(".bounds")?.textContent.includes("第 1 章"),
    "Marked progress",
  );
  select(line("陆桥把信交给苏禾。"), "陆桥");
  await wait(() => q(".term")?.textContent === "陆桥", "Character card");
  await click("问前文");
  await click("第一次出现在哪里？");
  await wait(
    () => q(".excerpt")?.textContent.includes("邮差"),
    "Previous quote",
  );
  q(".excerpt").click();
  await wait(() => q("dialog .original"), "Original");
  q("dialog button").click();
  await click("和谁有来往？对方第一次出现在哪？");
  await wait(
    () => q(".toolTrace summary")?.textContent.includes("2 次查找"),
    "Follow-up lookup",
  );
  q(".toolTrace summary").click();
  assert.match(q(".toolTrace ol").textContent, /沿第 1 步线索查首次提及/);
  assert.equal(document.querySelectorAll(".excerpt").length, 2);
  assert.match(q(".excerpt").textContent, /苏禾回到雾港/);
  await click("关系");
  await wait(() => q(".edge")?.textContent.includes("苏禾"), "Relationship");
  await click("重置");
  await click("确认回退");
  await wait(() => q(".bounds")?.textContent.includes("还未设置"), "Rollback");
  assert(!q(".term") && !q(".edge"));
  await click("下一页");
  await wait(() => q("h1")?.textContent === "燕子的左翼", "Chapter 2");
  await click("书架");
  await wait(() => q(".shelfItem"), "Shelf");
  console.log(
    "Reader DOM, API, selections, agent, original, rollback, paging OK",
  );
}
const book = async () => (await (await fetch("/api/books")).json())[0];
const line = (text) => byText(text, ".line p");
const position = (row) => Number(row.dataset.pos);

function scrollToRow(row) {
  // jsdom has no layout. Put all earlier paragraphs above the sticky header.
  for (const el of document.querySelectorAll(".line p")) {
    el.getBoundingClientRect = () => ({
      bottom: position(el) < position(row) ? -5 : 150,
    });
  }
  window.dispatchEvent(new window.Event("scroll"));
}

function select(row, term) {
  const node = row.firstChild.firstChild;
  const start = node.textContent.indexOf(term);
  assert.ok(start >= 0);
  const range = document.createRange();
  range.setStart(node, start);
  range.setEnd(node, start + term.length);
  window.getSelection().removeAllRanges();
  window.getSelection().addRange(range);
  row.dispatchEvent(new window.MouseEvent("mouseup", { bubbles: true }));
}

async function mark() {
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

async function resume() {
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

async function reopen() {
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

async function exit() {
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

async function mentions() {
  const headings = () =>
    [...document.querySelectorAll(".excerpt .meta")].map((el) =>
      el.textContent.trim(),
    );
  // Enter a search via the native setter so React observes the input event.
  const input = q(".find input");
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  ).set;
  setter.call(input, "林安");
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
  await click("查找");
  await wait(() => q(".term")?.textContent === "林安", "Namesake card");
  assert.deepEqual(headings(), [
    "首次提及 · 第 2 行",
    "此前最近提及 · 第 4 行",
    "当前选区 · 第 5 行",
  ]);
  const names = [...document.querySelectorAll(".excerpt mark")];
  assert.deepEqual(
    names.map((el) => el.textContent),
    ["林安", "林安", "林安"],
  );
  assert.match(names[0].nextSibling.textContent, /^是医生/);
  assert.match(names[1].nextSibling.textContent, /^是木匠/);
  assert.doesNotMatch(q(".results").textContent, /山顶/);
  select(line("另一个林安是木匠。"), "林安");
  await wait(
    () => headings()[0]?.includes("首次 · 此前最近提及"),
    "Combined first and previous",
  );
  assert.deepEqual(headings(), [
    "首次 · 此前最近提及 · 第 2 行",
    "其他提及 · 第 5 行",
    "当前选区 · 第 4 行",
  ]);
  for (const [sentence, term, number] of [
    ["医生留下信。", "信", 3],
    ["白露捡起伞。", "白露", 6],
  ]) {
    select(line(sentence), term);
    await wait(() => q(".term")?.textContent === term, term);
    assert.deepEqual(headings(), ["首次提及 · 第 " + number + " 行"]);
    assert.equal(q(".excerpt mark").textContent, term);
    assert.match(q(".results").textContent, /此前未找到相同写法/);
  }
}

try {
  await import("./dist" + q("script[type=module]").getAttribute("src"));
  await wait(() => q(".prose"), "Reader");
  await lastProgress.response;
  const scenarios = { agent, mark, resume, reopen, exit, mentions };
  const scenario = process.argv[3] || "agent";
  if (Object.hasOwn(scenarios, scenario)) await scenarios[scenario]();
  else {
    const { testAssistant } = await import("./test-assistant.mjs");
    await testAssistant(scenario, {
      q,
      click,
      wait,
      select,
      line,
      book,
      scrollToRow,
    });
  }
  process.exit(0);
} catch (e) {
  console.error(e);
  process.exit(1);
}
