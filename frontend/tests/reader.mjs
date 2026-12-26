import assert from "node:assert/strict";
import { q, click, wait, select, line, readingClock } from "./dom.mjs";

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

export async function directQuestion() {
  await click("问前文");
  await wait(() => q(".question input"), "Ask without selecting");
  assert(!q(".term") && !q(".find"));
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  ).set;
  const ask = (question) => {
    const input = q(".question input");
    setter.call(input, question);
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
    q(".question button").click();
  };
  ask("之前谁捡起了伞？");
  const quote = await wait(() => q(".excerpt"), "Direct answer");
  assert.match(quote.textContent, /白露捡起伞。/);
  assert.match(q(".toolTrace ol").textContent, /从问题/);
  quote.click();
  await wait(() => q("dialog .original"), "Direct quote");
  assert.doesNotMatch(q("dialog").textContent, /山顶/);
  q("dialog button").click();
  await wait(() => !q("dialog"), "Close source");
  ask("谁去了山顶？");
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
