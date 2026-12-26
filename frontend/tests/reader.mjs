import assert from "node:assert/strict";
import {
  q,
  book,
  fill,
  click,
  wait,
  select,
  line,
  readingClock,
} from "./dom.mjs";

export async function agent() {
  assert.equal(q("h1").textContent, "迟到的信");
  await wait(
    () => q(".mode")?.textContent.includes("本地规则模式"),
    "Rules enabled",
  );
  assert.doesNotMatch(q(".mode").textContent, /暂停|不可用/);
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
  assert.equal(q(".toolTrace").open, false);
  assert(q(".excerpt + .toolTrace"), "Show evidence before retrieval details");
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
  fill(".find input", "林安");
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

export async function directQuestion() {
  await click("问前文");
  await wait(() => q(".question input"), "Ask without selecting");
  assert(!q(".term") && !q(".find"));
  const ask = async (question) => {
    fill(".question input", question);
    (await wait(() => q(".question button:enabled"), "Question ready")).click();
  };
  await ask("之前谁捡起了伞？");
  const quote = await wait(() => q(".excerpt"), "Direct answer");
  assert.match(quote.textContent, /白露捡起伞。/);
  assert.match(q(".toolTrace ol").textContent, /从问题/);
  quote.click();
  await wait(() => q("dialog .original"), "Direct quote");
  assert.doesNotMatch(q("dialog").textContent, /山顶/);
  q("dialog button").click();
  await wait(() => !q("dialog"), "Close source");
  await ask("谁去了山顶？");
  await wait(
    () => q(".results").textContent.includes("未找到足够依据"),
    "Unread",
  );
  assert(!q(".excerpt"));
  select(line("白露捡起伞。"), "白露");
  await wait(() => q(".term")?.textContent === "白露", "Switch to selected");
  await click("问前文");
  await wait(() => q(".questionContext button"), "Selection chip");
  q(".questionContext button").click();
  await wait(
    () => !q(".term") && q(".question input"),
    "Back to direct questions",
  );
  assert.equal(q(".question input").value, "");
}

export async function questionsInLookup() {
  const question = "之前谁捡起了伞";
  fill(".find input", question);
  await click("提问");
  const result = await wait(() => q(".excerpt"), "Inline quote");
  assert.match(result.textContent, /第 6 行.*白露捡起伞/);
  assert.equal(q(".tabs [aria-pressed=true]").textContent, "原文");
  result.click();
  await wait(() => q("dialog .original"), "Inline preview");
  assert.equal(q("dialog mark").textContent, "白露捡起伞。");
  q("dialog button").click();
  await wait(() => !q("dialog"), "Close source");
  await click("问前文");
  await wait(() => q(".question input"), "Standalone question");
  assert.equal(q(".question input").value, "");
  fill(".question input", "谁留下了信？");
  q(".question button").click();
  await wait(
    () => q(".excerpt")?.textContent.includes("医生留下信"),
    "Separate answer",
  );
  await click("关系");
  await wait(() => q(".find input")?.value === question, "Shared lookup");
  fill(".find input", "谁去了山顶？");
  await click("提问");
  await wait(
    () => q(".results").textContent.includes("未找到足够依据"),
    "Hidden passage",
  );
  assert.equal(q(".tabs [aria-pressed=true]").textContent, "关系");
  assert(!q(".excerpt"));
  await click("问前文");
  await wait(
    () => q(".question input")?.value === "谁留下了信？",
    "Preserved question",
  );
  assert.match(q(".excerpt").textContent, /医生留下信/);
  await click("原文");
  await wait(() => q(".find input"), "Back to search");
  fill(".find input", "林安");
  await click("查找");
  await wait(() => q(".term")?.textContent === "林安", "Name card");
  fill(".find input", "谁捡起了伞？");
  await click("提问");
  await wait(
    () => q(".excerpt")?.textContent.includes("白露捡起伞"),
    "Independent of old name",
  );
  assert(!q(".term"));
}

export async function collapseAssistant() {
  select(line("白露捡起伞。"), "白露");
  await wait(() => q(".term")?.textContent === "白露", "Card");
  await click("问前文");
  await click("第一次出现在哪里？");
  await wait(() => q(".excerpt")?.textContent.includes("白露"), "Answer");
  q(".assistantToggle").click();
  await wait(() => q(".layout.solo"), "Collapsed layout");
  assert.equal(localStorage.getItem("assistant-collapsed"), "true");
  assert.equal(q(".assistantToggle").getAttribute("aria-expanded"), "false");
  q(".assistantToggle").click();
  await wait(() => !q(".layout.solo"), "Reopen assistant");
  assert.equal(q(".question input").value, "第一次出现在哪里？");
  assert.match(q(".excerpt").textContent, /白露捡起伞/);
  assert.equal(q(".prose .selected").textContent, "白露");
  q(".readerBar button").click();
  await wait(() => q(".toc [aria-current]"), "Current chapter");
  assert(q('.toc [aria-current] [aria-label="已读"]'), "Preserve both states");
}

export async function chapterDirectory() {
  assert.equal(q(".readerBar button").textContent, "目录");
  assert.doesNotMatch(q(".top").textContent, /目录/);
  assert.equal(q(".pageNav").nextElementSibling.textContent, "全书已读 0%");
  assert.deepEqual(
    [...document.querySelectorAll(".pageNav button")].map((b) => b.textContent),
    ["上一章", "目录", "下一章"],
  );
  q(".pageNav button:nth-child(2)").click();
  await wait(() => q(".toc button"), "Contents loaded");
  assert.equal(q(".toc [aria-current] .chapterName").textContent, "归途");
  fill(".jump input", "不存在");
  await wait(() => q(".toc").textContent.includes("未找到"), "Empty search");
  assert(q(".jump .primary").disabled);
  fill(".jump input", "晴天");
  await wait(
    () => q(".toc .chapterName")?.textContent === "晴天",
    "Search by name",
  );
  assert.equal(document.querySelectorAll(".toc button").length, 1);
  await click("跳转");
  await wait(() => q("h1").textContent === "晴天", "Go to chapter");
  assert(q(".bounds").textContent.includes("暂无已读记录"));
  q(".readerBar button").click();
  await wait(() => q(".toc [aria-current]"), "Reopen contents");
  assert.equal(q(".toc [aria-current] .chapterName").textContent, "晴天");
  fill(".jump input", "第 1 章");
  await wait(
    () => q(".toc .chapterName")?.textContent === "归途",
    "Search by number",
  );
  await click("定位当前章");
  await wait(() => q(".toc [aria-current]"), "Locate");
  assert.equal(q(".jump input").value, "");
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
    () => !panel.hidden && document.activeElement === q(".question input"),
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
