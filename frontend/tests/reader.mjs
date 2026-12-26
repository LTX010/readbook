import assert from "node:assert/strict";
import { q, book, click, wait, select, line, readingClock } from "./dom.mjs";

export async function agent() {
  assert.equal(q("h1").textContent, "迟到的信");
  const clock = readingClock();
  clock.atEnd();
  clock.advance(10000);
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
  await wait(
    () => q(".bounds")?.textContent.includes("暂无已读记录"),
    "Rollback",
  );
  assert(!q(".term") && !q(".edge"));
  await click("下一章");
  await wait(() => q("h1")?.textContent === "燕子的左翼", "Chapter 2");
  await click("书架");
  await wait(() => q(".shelfItem"), "Shelf");
  console.log(
    "Reader DOM, API, selections, agent, original, rollback, paging OK",
  );
}

export async function mentions() {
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

export async function immersive() {
  const root = document.documentElement;
  const key = (key, target = window) =>
    target.dispatchEvent(
      new window.KeyboardEvent("keydown", { key, bubbles: true }),
    );
  const active = () => root.dataset.immersive === "true";
  key("i");
  await wait(active, "Immersive mode");
  assert(!q(".harbor"));
  window.scrollY = 240;
  window.dispatchEvent(new window.Event("scroll"));
  assert(root.classList.contains("quiet"));
  q(".prose").click();
  assert(!root.classList.contains("quiet"));
  key("c");
  await wait(() => q("dialog h2")?.textContent === "目录", "Contents shortcut");
  key("ArrowRight", q(".jump input"));
  assert.equal(q("h1").textContent, "归途");
  q("dialog button").click();
  await wait(() => !q("dialog"), "Closed contents");
  key("a");
  const search = q(".find input");
  await wait(
    () => document.activeElement === search,
    "Focus the inline assistant",
  );
  assert(!q(".veil") && !q(".reader[inert]") && !q(".asideWrap[role=dialog]"));
  key("Escape", search);
  assert.notEqual(document.activeElement, search);
  assert(active());
  key("Escape");
  await wait(() => !active(), "Normal reading");
  key("ArrowRight");
  await wait(() => q("h1").textContent === "晴天", "Next chapter");
  await click("书架");
  await wait(
    () => q(".shelfItem small")?.textContent.includes("上次读到第 2 章"),
    "Shelf bookmark",
  );
  assert.equal(
    (await book()).cursor,
    0,
    "Navigation alone cannot grant access",
  );
}

export async function typography() {
  q(".textbtn").click();
  await wait(() => q(".settings"), "Settings");
  await click("暖纸");
  await click("系统字体");
  q('[aria-label="增大字号"]').click();
  await click("宽");
  q(".leading button:last-child").click();
  q(".spacing button:first-child").click();
  const saved = () => JSON.parse(localStorage.getItem("reading-preferences"));
  await wait(() => saved()?.spacing === "compact", "Save typography");
  assert.deepEqual(saved(), {
    theme: "paper",
    font: "sans",
    size: 21,
    leading: "loose",
    spacing: "compact",
    width: "wide",
    immersive: false,
  });
  assert.equal(document.documentElement.dataset.theme, "paper");
  await click("深色");
  await wait(
    () => document.documentElement.dataset.theme === "dark",
    "Dark mode",
  );
  await click("恢复默认排版");
  await wait(
    () => saved().size === 20 && saved().theme === "light",
    "Restore defaults",
  );
}

export async function immersiveAssistant() {
  const root = document.documentElement;
  q(".focusToggle").click();
  await wait(
    () => root.dataset.immersive === "true",
    "Enter immersive reading",
  );
  window.scrollY = 200;
  window.dispatchEvent(new window.Event("scroll"));
  select(line("林安是医生。"), "林安");
  await wait(() => q(".term")?.textContent === "林安", "Inline character card");
  assert(root.classList.contains("quiet"));
  assert(!q(".veil") && !q(".reader[inert]"));
  await click("问前文");
  await click("第一次出现在哪里？");
  await wait(() => q(".excerpt")?.textContent.includes("医生"), "Answer");
  q(".excerpt").click();
  await wait(() => q("dialog .original"), "Source");
  q("dialog button").click();
  await wait(() => !q("dialog"), "Back to the chapter");
  assert.equal(window.scrollY, 200);
  assert(root.classList.contains("quiet"));
  assert.equal(root.dataset.immersive, "true");
  assert.equal(q(".prose .selected").textContent, "林安");
  const toggle = q(".top .assistantToggle");
  const panel = q("#reader-assistant");
  assert.equal(
    document.querySelectorAll('[aria-controls="reader-assistant"]').length,
    1,
  );
  assert(!q(".closeAside"));
  assert.equal(toggle.getAttribute("aria-expanded"), "true");
  toggle.click();
  await wait(() => panel.hidden && q(".layout.solo"), "Fold inline assistant");
  assert.equal(localStorage.getItem("assistant-collapsed"), "true");
  assert.equal(toggle.getAttribute("aria-expanded"), "false");
  assert.equal(root.dataset.immersive, "true");
  toggle.click();
  await wait(
    () => !panel.hidden && !q(".layout.solo"),
    "Reopen inline assistant",
  );
  assert.equal(q(".question input").value, "第一次出现在哪里？");
  assert.match(q(".excerpt").textContent, /林安是医生/);
  assert.equal(q(".prose .selected").textContent, "林安");
  q(".focusToggle").click();
  await wait(() => root.dataset.immersive === "false", "Normal mode");
  assert.match(q(".excerpt").textContent, /林安是医生/);
  toggle.click();
  await wait(() => panel.hidden, "Fold in normal mode");
  window.dispatchEvent(new window.KeyboardEvent("keydown", { key: "a" }));
  await wait(
    () => !panel.hidden && document.activeElement === q(".find input"),
    "Open folded assistant by keyboard",
  );
  assert.equal(localStorage.getItem("assistant-collapsed"), "false");
}

export async function immersiveMobile() {
  const root = document.documentElement;
  q(".focusToggle").click();
  await wait(() => root.dataset.immersive === "true", "Immersive mobile");
  window.scrollY = 240;
  window.dispatchEvent(new window.Event("scroll"));
  const trigger = q(".assistantToggle");
  assert.equal(trigger.textContent, "前情助手");
  trigger.click();
  await wait(
    () => q(".asideWrap[role=dialog]") && q(".reader[inert]"),
    "Mobile drawer",
  );
  assert.equal(trigger.getAttribute("aria-expanded"), "true");
  q(".closeAside").click();
  await wait(
    () => !q(".reader[inert]") && document.activeElement === trigger,
    "Restore mobile focus",
  );
  assert.equal(window.scrollY, 240);
  assert(root.classList.contains("quiet"));
  assert.equal(root.dataset.immersive, "true");
  select(line("林安是医生。"), "林安");
  await wait(
    () => q(".asideWrap.show .term")?.textContent === "林安",
    "Mobile selection",
  );
  assert.equal(root.dataset.immersive, "true");
}
