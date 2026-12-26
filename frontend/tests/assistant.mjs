import assert from "node:assert/strict";
import { setImmediate as nextTurn } from "node:timers/promises";

import {
  q,
  fill,
  click,
  wait,
  select,
  line,
  book,
  scrollToRow,
} from "./dom.mjs";

const first = "林安在河滩捡到纸舟。";
const transfer = "林安把纸舟交给苏禾。";
const home = "林安沿河回家。";
const other = "林安在山顶修路。";
const question = "第一次出现在哪里？";

// The server completes each real request. Hold its decoded body until the
// test has changed the current book, revision or selection.
function holdNext(endpoint, { beforeSend = false } = {}) {
  const fetch = globalThis.fetch;
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const held = {
    async deliver() {
      release();
      // Run the async fetch continuation and the resulting React render.
      await nextTurn();
      await nextTurn();
    },
  };
  globalThis.fetch = async (url, init) => {
    if (!url.split("?")[0].endsWith("/" + endpoint)) return fetch(url, init);
    held.requested = true;
    globalThis.fetch = fetch;
    if (beforeSend) await gate;
    const response = await fetch(url, init);
    const json = response.json.bind(response);
    response.json = async () => {
      held.body = await json();
      await gate;
      return held.body;
    };
    return response;
  };
  return held;
}

const card = async (rowText, name = "林安") => {
  select(line(rowText), name);
  await wait(() => q(".term")?.textContent === name, "Card " + name);
};
const openOtherBook = async () => {
  await click("书架");
  const button = await wait(
    () =>
      [...document.querySelectorAll(".shelfItem button")].find((el) =>
        el.textContent.includes("山路"),
      ),
    "Second book",
  );
  button.click();
  await wait(() => q("h1").textContent === "山路", "Book change");
  assert(!q(".term") && !q(".edge") && !q(".excerpt"));
  await card(other);
  await click("问前文");
  await click(question);
  await wait(
    () => q(".excerpt")?.textContent.includes("山顶"),
    "New book answer",
  );
};
const checkOther = () => {
  assert.equal(q("h1").textContent, "山路");
  assert.match(q(".excerpt").textContent, /山顶/);
  assert.doesNotMatch(q(".assistant").textContent, /纸舟|河滩|苏禾/);
  assert(!q("dialog") && !q("[role=alert]"));
};
const rollbackToSelection = async () => {
  if (q(".selected")?.closest("p") !== line(first)) {
    await card(first);
    await wait(
      () => q(".selected")?.closest("p") === line(first),
      "Earlier selection",
    );
  }
  await click("回退到选区");
  await wait(
    () => q(".bounds").textContent.includes("第 2 段"),
    "Reduced scope",
  );
  assert(!q(".edge") && !q(".toolTrace") && !q("dialog"));
  await wait(() => q(".term")?.textContent === "林安", "Card after rollback");
  assert.doesNotMatch(q(".assistant").textContent, /苏禾|回家|地图/);
};
const holdPreview = async () => {
  const old = holdNext("source");
  q(".excerpt").click();
  await wait(() => old.body, "First book source");
  assert.match(old.body.right, /苏禾/);
  return old;
};

export async function sources() {
  scrollToRow(line(transfer));
  await wait(
    async () =>
      (await book()).view_offset === Number(line(transfer).dataset.pos),
    "Saved paragraph",
  );
  await card(transfer);
  const before = await book();
  const prefix = [
    "第一章 纸舟",
    first,
    "苏禾在桥边等船。",
    transfer,
    home,
  ].join("\n");
  const preview = async (button, paragraph, highlight) => {
    const state = q(".results").textContent;
    button.click();
    const original = await wait(() => q("dialog .original"), "Source dialog");
    assert.equal(
      q("dialog h2").textContent,
      "第 1 章 · 第 " + paragraph + " 段",
    );
    assert.equal(original.textContent, prefix);
    assert.equal(original.querySelector("mark").textContent, highlight);
    assert.equal(
      original.querySelector("mark").previousSibling.textContent.length,
      prefix.indexOf(highlight),
    );
    q("dialog button").click();
    await wait(() => !q("dialog"), "Close source");
    assert.equal(q(".results").textContent, state);
    assert.equal(q(".term").textContent, "林安");
    assert.equal(q(".prose .selected").textContent, "林安");
    assert.equal(q(".prose .selected").closest("p"), line(transfer));
    assert.deepEqual(await book(), before);
  };
  await preview(q(".excerpt"), 2, "林安");
  await click("问前文");
  await click(question);
  await preview(await wait(() => q(".excerpt"), "Answer"), 2, first);
  assert.equal(q(".question input").value, question);
  await click("关系");
  await preview(await wait(() => q(".edge"), "Relation"), 4, transfer);
  await click("问前文");
  assert.equal(q(".question input").value, question);
}

export async function switchPeople() {
  const old = holdNext("mentions");
  select(line(first), "林安");
  await wait(() => old.body, "First card");
  assert.equal(old.body.term, "林安");
  await card("苏禾在桥边等船。", "苏禾");
  await old.deliver();
  assert.equal(q(".term").textContent, "苏禾");
  assert.equal(q(".excerpt mark").textContent, "苏禾");
}

export async function cachedResults() {
  // The selection remains authorized. Its later references no longer are.
  await card(first);
  await click("问前文");
  await click("和谁有关系？");
  await wait(() => q(".excerpt")?.textContent.includes(transfer), "Old answer");
  await click("关系");
  await wait(() => q(".edge")?.textContent.includes("苏禾"), "Old relation");
  await rollbackToSelection();
  await wait(() => q(".term")?.textContent === "林安", "Refreshed card");
  assert.equal(document.querySelectorAll(".excerpt").length, 1);
  assert.doesNotMatch(q(".assistant").textContent, /苏禾|回家|地图/);
  q(".excerpt").click();
  const source = await wait(() => q("dialog .original"), "Clipped source");
  assert.equal(source.textContent, "第一章 纸舟\n林安");
  q("dialog button").click();
  await click("问前文");
  assert.equal(q(".question input").value, "");
  assert(!q(".excerpt") && !q(".toolTrace"));
}

export async function latePreview() {
  await card(transfer);
  const old = await holdPreview();
  await card("苏禾在桥边等船。", "苏禾");
  await old.deliver();
  assert(!q("dialog"), "Source from the previous selection reopened");
}

export async function previewDuringNavigation() {
  await card(transfer);
  const old = await holdPreview();
  await click("目录");
  await wait(() => q("dialog h2")?.textContent === "目录", "Contents");
  await old.deliver();
  assert.equal(q("dialog h2").textContent, "目录");
}

export async function staleErrors() {
  await card(transfer);
  // These reach the server only after rollback; 409 is correct, a reload is not.
  let reloads = 0;
  globalThis.location = { reload: () => reloads++ };
  const source = holdNext("source", { beforeSend: true });
  q(".excerpt").click();
  await wait(() => source.requested, "Source request");
  const find = holdNext("find", { beforeSend: true });
  await click("查找");
  await wait(() => find.requested, "Find request");
  await rollbackToSelection();
  await openOtherBook();
  for (const held of [source, find]) {
    await held.deliver();
    await wait(() => held.body, "Old scope response");
    assert.equal(held.body.code, "SCOPE_CHANGED");
    await nextTurn();
  }
  assert.equal(reloads, 0, "Old errors should not reload a different book");
  checkOther();
}

export async function rollbackThenJump() {
  const progress = holdNext("progress", { beforeSend: true });
  await click("重置");
  await wait(() => progress.requested, "Pending rollback");
  await click("目录");
  (await wait(() => q(".toc button:nth-child(2)"), "Chapter 2")).click();
  await nextTurn();
  await progress.deliver();
  await wait(() => q("h1").textContent === "晴天", "Jump after reset");
  await wait(
    () => q(".bounds").textContent.includes("暂无已读记录"),
    "Updated scope",
  );
  const saved = await book();
  assert.equal(saved.cursor, 0);
  assert.equal(saved.revision, 2);
  assert.equal(q("h1").textContent, "晴天");
}

export async function lateProgress() {
  await card(transfer);
  const progress = holdNext("progress");
  await click("重置");
  await wait(() => progress.body, "Stored rollback");
  assert.equal(progress.body.revision, 2);
  await openOtherBook();
  const unexpected = holdNext("page");
  await progress.deliver();
  assert(
    !unexpected.requested,
    "Late progress initiated navigation back to old book",
  );
  checkOther();
}

async function delayedResults({ rollback, switchBook }) {
  await card(transfer);
  const preview = await holdPreview();
  await click("问前文");
  const answer = holdNext("ask");
  await click("和谁有关系？");
  await wait(() => answer.body, "Delayed answer");
  assert.equal(answer.body.items[0].text, transfer);
  const links = holdNext("relations");
  await click("关系");
  await wait(() => links.body, "Delayed relations");
  assert.equal(links.body.items[0].object, "苏禾");
  if (rollback) await rollbackToSelection();
  if (!switchBook) {
    await card(first);
    await click("问前文");
    await click("和谁有关系？");
    await wait(() => q(".toolTrace"), "Answer in reduced scope");
    assert(!q(".excerpt"));
  } else await openOtherBook();
  await links.deliver();
  await answer.deliver();
  await preview.deliver();
  if (!switchBook) {
    assert(!q(".excerpt") && !q("dialog"));
    assert.match(q(".results").textContent, /未找到足够依据/);
  } else checkOther();
  const current = holdNext("relations");
  await click("关系");
  await wait(() => current.body, "Current relations");
  await current.deliver();
  if (!switchBook) {
    assert.deepEqual(current.body.items, []);
    assert(!q(".edge"));
  } else {
    await wait(
      () => q(".edge")?.textContent.includes("程青"),
      "New book relation",
    );
  }
  assert.doesNotMatch(q(".assistant").textContent, /苏禾/);
}

export const rollback = () =>
  delayedResults({ rollback: true, switchBook: false });
export const rollbackThenSwitch = () =>
  delayedResults({ rollback: true, switchBook: true });
export const switchBooks = () =>
  delayedResults({ rollback: false, switchBook: true });

export async function lateLookupAnswer() {
  const old = holdNext("ask");
  fill(".find input", "纸舟交给了谁？");
  await click("提问");
  await wait(() => old.body, "Old answer");
  assert.equal(old.body.items[0].text, transfer);
  fill(".find input", "谁捡到了纸舟？");
  await click("提问");
  await wait(() => q(".excerpt")?.textContent.includes(first), "New answer");
  await old.deliver();
  assert.match(q(".excerpt").textContent, /林安在河滩捡到纸舟/);
  assert.doesNotMatch(q(".results").textContent, /苏禾/);
}

export async function externalQuestions() {
  await wait(
    () => q(".mode").textContent.includes("外部模型"),
    "External mode",
  );
  for (const [tab, query, expected] of [
    ["原文", "谁捡起了伞？", "白露捡起伞"],
    ["关系", "谁留下了信？", "医生留下信"],
    ["问前文", "谁捡起了伞？", "白露捡起伞"],
  ]) {
    await click(tab);
    const form = tab === "问前文" ? ".question" : ".find";
    await wait(() => q(form), tab);
    assert.match(q(".assistant").textContent, /已启用外部模型.*模型服务商/);
    fill(form + " input", query);
    q(form + (form === ".question" ? " button" : " .findGo")).click();
    await wait(
      () => q(".excerpt")?.textContent.includes(expected),
      "Model answer",
    );
    assert.match(q(".toolTrace").textContent, /模型规划与选证/);
  }
  await click("原文");
  await wait(() => q(".find input"), "Lookup");
  fill(".find input", "林安");
  await click("查找");
  await wait(() => q(".term")?.textContent === "林安", "Local name lookup");
}

export async function characterCard() {
  const before = await book();
  select(line("医师林安左眉有一道浅疤，穿青色长衫。"), "林安");
  await wait(() => q(".term")?.textContent === "林安", "Selected name");
  await click("形象");
  const doctor = await wait(
    () => q(".characterChoice strong"),
    "Choose namesake",
  );
  assert.equal(doctor.textContent, "医师");
  assert.equal(document.querySelectorAll(".characterChoice").length, 2);
  assert(!q(".portrait"));
  doctor.click();
  await wait(() => q(".visualTraits"), "Matched appearance");
  assert.match(q(".visualTraits").textContent, /左眉有一道浅疤、穿青色长衫/);
  assert.match(q(".portrait").textContent, /外部图像服务/);
  assert.doesNotMatch(q(".character").textContent, /刨子|木匠|长剑/);
  q(".portrait summary").click();
  q(".portrait .excerpt").click();
  await wait(() => q("dialog .original"), "Portrait source");
  assert.match(q("dialog mark").textContent, /医师林安左眉/);
  q("dialog button").click();
  await wait(() => !q("dialog"), "Return");
  assert.equal(q(".prose .selected").textContent, "林安");
  await click("生成立绘");
  await wait(() => q(".portrait [role=status]"), "Generation failed");
  assert.match(q(".character").textContent, /救下阿兰/);
  await click("重新生成");
  await wait(() => q(".portrait img"), "Image");
  assert.equal(q(".portrait figcaption").textContent, "AI 示意图");
  await click("原文");
  await wait(() => q(".term"), "Go back to mentions");
  await click("形象");
  await wait(() => q(".characterChoice strong"), "Pick again");
  q(".characterChoice strong").click();
  await wait(() => q(".portrait img"), "Reused image");
  await click("切换身份");
  await wait(() => q(".characterChoice"), "Change identity");
  document.querySelectorAll(".characterChoice strong")[1].click();
  await wait(
    () => q(".visualTraits")?.textContent.includes("刨子"),
    "Carpenter",
  );
  assert(!q(".portrait img"));
  const old = holdNext("portrait");
  await click("生成立绘");
  await wait(() => old.body, "Old image pending");
  fill(".find input", "白露");
  await click("查找");
  await wait(
    () => q(".characterFact strong")?.textContent === "白露",
    "New name",
  );
  await old.deliver();
  assert.equal(q(".tabs [aria-pressed=true]").textContent, "形象");
  assert.match(q(".character").textContent, /暂无足够的外貌描写/);
  assert(!q(".portrait img") && !q(".portrait .soft"));
  assert.deepEqual(await book(), before);
  await click("重置");
  await wait(() => q(".bounds").textContent.includes("暂无已读记录"), "Reset");
  assert(!q(".character"));
}

export async function characterFromUnreadPage() {
  await click("下一页");
  await wait(() => q("h1")?.textContent === "晴天", "Unread chapter");
  const row = line("林安去了山顶。");
  select(row, "林安");
  await click("形象");
  await wait(() => q(".characterChoice"), "Same name in earlier chapter");
  assert.doesNotMatch(q(".character").textContent, /山顶/);
  assert.equal(q(".prose .selected").textContent, "林安");
  const revision = (await book()).revision;
  select(row, "山顶");
  await wait(
    () => q(".results").textContent.includes("已读部分暂无相关记录"),
    "Only in unread passage",
  );
  assert(!q(".character") && !q(".portrait"));
  assert.equal((await book()).revision, revision);
}

export async function reviewProfile() {
  await click("形象");
  fill(".find input", "林安");
  await click("查找");
  await wait(
    () => q(".visualTraits")?.textContent.includes("折扇"),
    "Original profile",
  );
  assert.match(q(".character .toolTrace").textContent, /本地规则.*3 次查找/);
  assert.match(q(".profileReview").textContent, /人名和相关已读候选原文/);
  await click("用外部模型整理");
  await wait(
    () => q(".character .toolTrace")?.textContent.includes("外部模型"),
    "Model review",
  );
  assert.equal(q(".visualTraits").textContent, "穿青色长衫");
  assert(!q(".portrait img"));
  await click("生成立绘");
  await wait(() => q(".portrait img"), "Use reviewed image traits");
  assert.match(q(".character .toolTrace").textContent, /外部模型/);
}
