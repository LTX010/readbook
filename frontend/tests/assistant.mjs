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

export async function questionFieldsWithSelection() {
  const before = await book();
  const { revision } = before;
  const requests = [];
  const send = globalThis.fetch;
  globalThis.fetch = (url, init) => {
    if (url === `/api/books/${before.id}/ask`)
      requests.push(JSON.parse(init.body));
    return send(url, init);
  };

  const row = "岸边🌙𠮷安等船。";
  await card(row, "𠮷安");
  await click("问前文");
  await click(question);
  const answer = await wait(() => q(".excerpt"), "Selected answer");
  // CRLF is normalized to LF. Each emoji and the extended Han character count once.
  assert.deepEqual(requests.shift(), {
    revision,
    selection: { start: 9, end: 11 },
    question,
  });
  assert.match(q(".toolTrace ol").textContent, /从选区/);
  answer.click();
  const source = await wait(() => q("dialog .original"), "Unicode source");
  assert.equal(source.textContent, `第一章 🌊\n${row}\n许安把笔借给江兰。`);
  assert.equal(source.querySelector("mark").textContent, row);
  q("dialog button").click();
  await wait(() => !q("dialog"), "Close source");

  // Inline questions ignore the selection, but leave it available in 问前文.
  for (const [tab, question, quote] of [
    ["原文", "许安把笔借给谁？", "许安把笔借给江兰。"],
    ["关系", "谁在岸边等船？", row],
  ]) {
    await click(tab);
    await wait(() => q(".tabs [aria-pressed=true]")?.textContent === tab, tab);
    fill(".find input", question);
    await click("提问");
    await wait(
      () => q(".excerpt")?.textContent.includes(quote),
      tab + " answer",
    );
    assert.deepEqual(requests.shift(), { revision, selection: null, question });
    assert.match(q(".toolTrace ol").textContent, /从问题/);
    assert.equal(q(".prose .selected").textContent, "𠮷安");
  }

  await click("问前文");
  await wait(() => q(".questionContext button"), "Preserved selection");
  assert.equal(q(".question input").value, question);
  assert.match(q(".toolTrace ol").textContent, /从选区/);
  q(".questionContext button").click();
  await wait(() => !q(".term") && !q(".prose .selected"), "Clear selection");
  const unread = "江兰把笔交给谁？";
  fill(".question input", unread);
  q(".question button").click();
  await wait(
    () => q(".results").textContent.includes("未找到足够依据"),
    "Unread question",
  );
  globalThis.fetch = send;
  assert.deepEqual(requests, [{ revision, selection: null, question: unread }]);
  assert(!q(".excerpt") && !q(".fallback"));
  assert.doesNotMatch(q(".assistant").textContent, /林越/);
  assert.deepEqual(await book(), before);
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

export async function answerScope() {
  await card(first);
  await click("问前文");
  for (const change of [
    (r) => (r.book_id = "another-book"),
    (r) => r.revision++,
    (r) => r.cursor++,
    (r) => (r.items[0].end = r.cursor + 1),
  ]) {
    const response = holdNext("ask");
    await click(question);
    await wait(() => response.body, "Hold scoped response");
    change(response.body);
    await response.deliver();
    await wait(() => !q(".question input").readOnly, "Request finished");
    assert(!q(".excerpt"));
  }
  const valid = holdNext("ask");
  await click(question);
  await wait(() => valid.body, "Hold current answer");
  await valid.deliver();
  await wait(
    () => q(".excerpt")?.textContent.includes(first),
    "Valid answer after stale responses",
  );
  const source = await holdPreview();
  source.body.revision++;
  await source.deliver();
  assert(!q("dialog"));
  const correct = await holdPreview();
  await correct.deliver();
  await wait(() => q("dialog mark")?.textContent === first, "Current source");
}

export async function autonomousToolTrace() {
  fill(".find input", "林安把纸舟交给谁？");
  await click("提问");
  await wait(
    () => q(".excerpt")?.textContent.includes(transfer),
    "Verified quote",
  );
  const trace = q(".toolTrace").textContent;
  assert.match(trace, /模型复核与补查.*2 次查找/);
  assert.match(
    trace,
    /理解问题与拆解任务.*分析证据.*复核证据.*选择补查方式.*核对出处/,
  );
  assert.match(trace, /查询长期记忆.*0 条原文.*查询人物/);
  assert.match(q(".assistant").textContent, /本机模型已就绪.*V2/);
  q(".excerpt").click();
  await wait(
    () => q("dialog mark")?.textContent === transfer,
    "Verified source",
  );
}

export async function revisedToolTrace() {
  fill(".find input", "林安把纸舟交给谁？");
  await click("提问");
  await wait(
    () => q(".excerpt")?.textContent.includes(transfer),
    "Verified quote after plan revision",
  );
  const trace = q(".toolTrace").textContent;
  assert.match(trace, /模型修正计划与复核.*1 次查找/);
  assert.match(trace, /复核证据.*修正问题理解与目标.*分析证据.*核对出处/);
  assert.doesNotMatch(trace, /重新理解交接对象|首次出现|wrong_target/);
}

export async function emptyToolTrace() {
  const answer = holdNext("ask");
  fill(".find input", "纸舟交给了谁？");
  await click("提问");
  await wait(() => answer.body, "Answer with tool names");
  answer.body.steps = [];
  await answer.deliver();
  await wait(() => q(".excerpt")?.textContent.includes(transfer), "Quote");
  assert.match(q(".toolTrace").textContent, /检查已读边界.*核对出处/);
}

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

export async function lateSelectedAnswer() {
  await card(transfer);
  await click("问前文");
  const old = holdNext("ask");
  await click(question);
  await wait(() => old.body, "First selection answer");
  assert.equal(old.body.items[0].text, first);

  const second = "苏禾在桥边等船。";
  await card(second, "苏禾");
  await click("问前文");
  await click(question);
  await wait(
    () => q(".excerpt")?.textContent.includes(second),
    "New selection answer",
  );
  await old.deliver();
  assert.equal(q(".term").textContent, "苏禾");
  assert.equal(q(".prose .selected").textContent, "苏禾");
  assert(q(".excerpt").textContent.includes(second));
  assert.doesNotMatch(q(".results").textContent, /河滩/);
}

export async function lateDirectAfterSelection() {
  const before = await book();
  await click("关系");
  const direct = holdNext("ask");
  fill(".find input", "谁捡到了纸舟？");
  await click("提问");
  await wait(() => direct.body, "Hold direct answer");
  assert.equal(direct.body.items[0].text, first);

  const second = "苏禾在桥边等船。";
  await card(second, "苏禾");
  await click("问前文");
  await click(question);
  await wait(
    () => q(".excerpt")?.textContent.includes(second),
    "Selected answer",
  );
  await direct.deliver();
  assert(q(".excerpt").textContent.includes(second));
  await click("关系");
  await wait(() => q(".find input")?.value === "苏禾", "New relation context");
  assert.equal(q(".prose .selected").textContent, "苏禾");
  assert(!q(".toolTrace") && !q(".fallback"));
  assert.doesNotMatch(q(".results").textContent, /河滩/);
  assert.deepEqual(await book(), before);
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
    assert.match(q(".toolTrace").textContent, /模型规划与复核/);
  }
  await click("原文");
  await wait(() => q(".find input"), "Lookup");
  fill(".find input", "林安");
  await click("查找");
  await wait(() => q(".term")?.textContent === "林安", "Local name lookup");
}
