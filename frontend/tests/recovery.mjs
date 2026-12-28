import assert from "node:assert/strict";
import { q, click, fill, wait, select, line } from "./dom.mjs";

const status = (text) =>
  wait(() => q(".mode")?.textContent.includes(text), text);
const available = async (ready) => {
  const result = await fetch("/fixture/available", {
    method: "POST",
    body: JSON.stringify({ ready }),
  });
  assert.equal(result.status, 204);
};

export async function recovery({ disconnected = false } = {}) {
  await status("正在连接本机模型");
  await available(false);
  await status("模型暂不可用");
  assert.match(q(".mode").textContent, /后台分析已暂停.*0\/1/);
  assert.match(q(".mode").textContent, /本地规则检索/);
  select(line("林安是医生。"), "林安");
  await wait(() => q(".term"), "Local lookup");
  await click("关系");
  await wait(
    () => q(".results").textContent.includes("已暂停"),
    "Paused relations",
  );
  await click("问前文");
  await click("第一次出现在哪里？");
  await wait(
    () => q(".excerpt")?.textContent.includes("医生"),
    "Offline answer",
  );
  q(".excerpt").click();
  await wait(() => q(".original mark"), "Source during outage");
  q("dialog button").click();

  await available(true);
  await status("本机模型已就绪");
  await status("1 个片段分析失败");
  await click("和谁有关系？");
  await wait(
    () => q(".fallback")?.textContent.includes("模型响应超时"),
    "Visible fallback",
  );
  assert(!q(".toolTrace").open);
  assert.match(q(".fallback").textContent, /本地规则检索/);
  assert.match(q(".results").textContent, /未找到足够依据/);
  assert(!q(".excerpt"));
  fill(".question input", "林安是医生吗？");
  q(".question button").click();
  await wait(
    () => q(".excerpt")?.textContent.includes("林安是医生。"),
    "Rule answer after timeout",
  );
  assert.match(q(".fallback").textContent, /模型响应超时/);
  assert.match(q(".toolTrace summary").textContent, /本地规则检索/);
  await click("关系");
  await wait(
    () => q(".results").textContent.includes("分析失败"),
    "Unfinished relations",
  );

  if (disconnected) {
    await available(false);
    await status("重新排队");
    await click("重新排队");
    await status("后台分析已暂停");
    assert(!q(".mode button"));
    await available(true);
    await status("已读片段已整理");
    assert.match(q(".mode").textContent, /1\/1/);
    return;
  }

  // A poll that began before retry must not restore the old failure count.
  const realFetch = globalThis.fetch;
  let resumePoll,
    resumeRetry,
    stale,
    retry,
    calls = 0;
  const oldGate = new Promise((resolve) => {
    resumePoll = resolve;
  });
  const retryGate = new Promise((resolve) => {
    resumeRetry = resolve;
  });
  globalThis.fetch = async (url, init) => {
    const response = await realFetch(url, init);
    if (url.includes("/analysis?") && !stale) {
      stale = await response.json();
      await oldGate;
      return Response.json(stale);
    }
    if (url.endsWith("/analysis/retry")) {
      calls++;
      retry = await response.json();
      await retryGate;
      return Response.json(retry);
    }
    return response;
  };
  await wait(() => stale, "Old status request");
  await click("重试");
  await wait(() => retry, "Retry response");
  assert.equal(retry.failed, 0);
  assert(q(".mode button").disabled);
  q(".mode button").click();
  resumeRetry();
  await wait(() => !q(".mode button"), "Retry accepted");
  await status("已读片段已整理");
  resumePoll();
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(q(".mode").textContent, /1\/1/);
  assert.equal(calls, 1);
  assert(!q(".mode button"));
  assert.equal(q(".term").textContent, "林安");

  let interrupted = true;
  globalThis.fetch = (url, init) =>
    url.includes("/analysis?") && interrupted
      ? Promise.reject(new TypeError("status unreachable"))
      : realFetch(url, init);
  await status("暂时无法获取分析状态");
  interrupted = false;
  await status("本机模型已就绪");
  assert(!q("[role=alert]"));
}
