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
Object.assign(globalThis, {
  window,
  document,
  localStorage: window.localStorage,
  Node: window.Node,
  MutationObserver: window.MutationObserver,
  requestAnimationFrame: (fn) => setTimeout(fn, 5),
  fetch: (url, init) => realFetch(new URL(url, origin), init),
});
window.HTMLElement.prototype.scrollIntoView = () => {};
window.HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
window.HTMLElement.prototype.showPopover = () => {};
window.scrollTo = () => {};
const wait = async (fn, name) => {
  for (let i = 0; i < 150; i++) {
    if (fn()) return fn();
    await delay(20);
  }
  throw Error("Missing " + name + " " + document.body.textContent.slice(-500));
};
const click = async (text) => (await wait(() => byText(text), text)).click();
try {
  await import("./dist" + q("script[type=module]").getAttribute("src"));
  await wait(() => q(".prose"), "Reader");
  assert.equal(q("h1").textContent, "迟到的信");
  await click("标记本页已读");
  await click("确认已读");
  await wait(
    () => q(".bounds")?.textContent.includes("第 1 章"),
    "Marked progress",
  );
  const line = byText("陆桥把信交给苏禾。", ".line p");
  const range = document.createRange();
  range.setStart(line.firstChild.firstChild, 0);
  range.setEnd(line.firstChild.firstChild, 2);
  window.getSelection().addRange(range);
  line.dispatchEvent(new window.MouseEvent("mouseup", { bubbles: true }));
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
  process.exit(0);
} catch (e) {
  console.error(e);
  process.exit(1);
}
