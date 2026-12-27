import assert from "node:assert/strict";
import { setImmediate as tick } from "node:timers/promises";
import { book, click, fill, line, q, select, wait } from "./dom.mjs";

const doctor = "医师林安左眉有一道浅疤，穿青色长衫。";
const quote = "医师林安说：“我留下。”";
const card = () => q(".character article");
const fact = (term) =>
  [...document.querySelectorAll(".character article .excerpt")].find((el) =>
    el.textContent.includes(term),
  );
const person = (role) =>
  [...document.querySelectorAll(".choice")].find((el) =>
    el.textContent.includes(role),
  );
const open = async () => {
  select(line(doctor), "林安");
  await wait(() => q(".term")?.textContent === "林安", "literal anchor");
  await click("形象");
  await wait(() => person("医师"), "namesakes");
  assert(!card());
};
async function inspect(el, text, chapter = 1) {
  el.focus();
  el.click();
  const source = await wait(() => q("dialog .original mark"), "source");
  assert.equal(source.textContent, text);
  assert.match(q("dialog h2").textContent, new RegExp("第 " + chapter + " 章"));
  const close = q("dialog button");
  close.focus();
  close.click();
  await wait(() => !q("dialog"), "return to reader");
  assert.equal(document.activeElement, el);
}

async function profile() {
  const before = await book();
  await open();
  const choice = person("医师");
  choice.focus();
  assert.equal(document.activeElement, choice);
  choice.click();
  await wait(() => fact("医师"), "identity");
  assert(!card().querySelector("img"));
  assert.doesNotMatch(card().textContent, /刨子/);
  await inspect(fact("医师"), doctor);
  q(".character details summary").click();
  await inspect(fact("浅疤"), doctor);
  await inspect(fact("我留下"), quote);
  assert.equal(q(".selected").textContent, "林安");
  assert.equal((await book()).view_offset, before.view_offset);
  assert.equal((await book()).revision, before.revision);
  await click("生成立绘");
  await wait(() => q(".character img"), "image");
  assert.match(card().textContent, /AI 示意图/);
  const mobile = window.innerWidth <= 840;
  assert.equal(!!q(".closeAside"), mobile);
  if (mobile)
    window.dispatchEvent(
      new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
  else q(".assistantToggle").click();
  await wait(
    () => q(".assistantToggle").getAttribute("aria-expanded") === "false",
    "collapsed",
  );
  q(".focusToggle").click();
  q(".textbtn").click();
  await click("深色");
  q("dialog button").click();
  await wait(() => !q("dialog"), "settings closed");
  q(".assistantToggle").click();
  await wait(() => q(".character img"), "revalidated cached image");
  person("木匠").click();
  await wait(() => fact("刨子"), "other role");
  assert(!q(".character img"));
  await click("生成立绘");
  await wait(
    () =>
      q(".character article [role=status]")?.textContent.includes("生成失败"),
    "recoverable error",
  );
  assert(fact("木门"));
  fill(".find input", "桑雨");
  await click("查找");
  await wait(() => q(".via"), "alias dependency");
  q(".character details summary").click();
  await inspect(q(".via"), "桑雨的别名是阿宁。", 2);
  await inspect(fact("长袍"), "阿宁穿蓝色长袍。");
  fill(".find input", "鹿平");
  await click("查找");
  await wait(
    () => q(".character").textContent.includes("暂无相关记录"),
    "missing",
  );
  assert(!card());
}
export { profile as profile320, profile as profile768, profile as profile1440 };

// Deliver the server's decoded response even when the UI cancelled its fetch.
function hold(endpoint) {
  let release, arrived;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const ready = new Promise((resolve) => {
    arrived = resolve;
  });
  const fetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (!url.endsWith("/" + endpoint)) return fetch(url, init);
    globalThis.fetch = fetch;
    const result = await fetch(url, init);
    const body = await result.json();
    result.json = async () => {
      arrived(init.signal);
      await gate;
      return body;
    };
    return result;
  };
  return {
    ready,
    async deliver() {
      release();
      await tick();
      await tick();
    },
  };
}
export async function profileLate() {
  await open();
  const slow = hold("profile");
  person("医师").click();
  const first = await slow.ready;
  person("木匠").click();
  await wait(() => fact("刨子"), "second person");
  await slow.deliver();
  assert(first.aborted && fact("刨子") && !fact("浅疤"));
  person("医师").click();
  await wait(() => fact("浅疤"), "first person");
  const image = hold("portrait");
  await click("生成立绘");
  const signal = await image.ready;
  assert.equal(
    q(".character article .soft [role=status]")?.textContent,
    "正在生成立绘…",
  );
  person("木匠").click();
  await wait(() => fact("刨子"), "switched");
  await image.deliver();
  assert(signal.aborted && !q(".character img"));
  const lateBook = hold("profile");
  person("医师").click();
  await lateBook.ready;
  await click("书架");
  (
    await wait(
      () =>
        [...document.querySelectorAll(".shelfItem button")].find((el) =>
          el.textContent.includes("远山"),
        ),
      "second book",
    )
  ).click();
  await wait(() => q("h1").textContent === "远山", "book changed");
  await lateBook.deliver();
  assert(!card() && !q(".character img"));
  await click("形象");
  fill(".find input", "童月");
  const removed = hold("profile");
  await click("查找");
  await removed.ready;
  await click("书架");
  (await wait(() => q('[aria-label="移除远山"]'), "remove")).click();
  await click("确认移除");
  await wait(() => q("h1")?.textContent === "遇见", "deleted");
  await removed.deliver();
  assert(!card());
}
export async function profileRollback() {
  await open();
  person("医师").click();
  await wait(() => fact("浅疤"), "first person");
  const image = hold("portrait");
  await click("生成立绘");
  await image.ready;
  await click("回退到选区");
  await wait(() => !card() && q(".term")?.textContent === "林安", "rollback");
  await image.deliver();
  await click("形象");
  await wait(() => card(), "new scope");
  assert(!q(".character img") && !fact("浅疤") && !person("医师"));
}
export async function profileQuestions() {
  const question = "林安第一次出现在哪里？";
  const original = globalThis.fetch;
  const calls = [];
  let direct;
  globalThis.fetch = async (url, init) => {
    if (url.endsWith("/ask")) calls.push(JSON.parse(init.body));
    return original(url, init);
  };
  for (const anchored of [false, true]) {
    if (anchored) {
      select(line(doctor), "林安");
      await wait(() => q(".term"), "anchor");
    }
    for (const tab of ["原文", "问前文", "关系"]) {
      await click(tab);
      await wait(
        () => q(".tabs [aria-pressed=true]")?.textContent === tab,
        "tab",
      );
      const form = tab === "问前文" ? ".question" : ".find";
      fill(form + " input", question);
      (
        await wait(
          () =>
            q(form + " button:enabled" + (form === ".find" ? ".findGo" : "")),
          "submit",
        )
      ).click();
      await tick();
      await wait(() => q(".toolTrace"), "answer");
      const sent = calls.at(-1);
      assert.equal(sent.question, question);
      assert.equal(!!sent.selection, anchored && tab === "问前文");
      if (!anchored) {
        const rendered = q(".results").textContent;
        assert(q(".results .excerpt"));
        direct ??= rendered;
        assert.equal(rendered, direct);
      }
    }
  }
  assert.equal(calls.length, 6);
}
export async function profileUnread() {
  await click("下一章");
  await wait(() => line("桑雨救下白露。"), "second");
  await click("下一章");
  await wait(() => line("林安从未见过鹿平。"), "unread");
  select(line("林安从未见过鹿平。"), "林安");
  await wait(
    () => q(".onboard")?.textContent.includes("选区超出"),
    "unread anchor",
  );
  await click("形象");
  await wait(() => person("医师"), "found read anchor");
  assert(!q(".character").textContent.includes("鹿平"));
}
