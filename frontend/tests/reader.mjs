import assert from "node:assert/strict";
import { q, fill, click, wait, select, line, readingClock } from "./dom.mjs";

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
  await click("下一页");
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
  q(".closeAside").click();
  await wait(() => q(".layout.solo"), "Collapsed layout");
  assert.equal(localStorage.getItem("assistant-collapsed"), "true");
  assert.equal(q(".desktopAgent").getAttribute("aria-expanded"), "false");
  q(".desktopAgent").click();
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
  assert.equal(q(".pageNav").previousElementSibling.textContent, "0% 已读");
  assert.deepEqual(
    [...document.querySelectorAll(".pageNav button")].map((b) => b.textContent),
    ["上一页", "目录", "下一页"],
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
