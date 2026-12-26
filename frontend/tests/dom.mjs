import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import fs from "node:fs";
import { setTimeout as delay } from "node:timers/promises";

const origin = process.argv[2];
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const dist = new URL("../dist/", import.meta.url);
const html = fs.readFileSync(new URL("index.html", dist), "utf8");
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
window.HTMLDialogElement.prototype.close = function () {
  this.open = false;
};
window.HTMLElement.prototype.showPopover = () => {};
window.scrollTo = (_, y) => {
  window.scrollY = y;
};
window.scrollBy = () => {};
window.Range.prototype.getBoundingClientRect = () => ({ top: 88 });
const wait = async (fn, name) => {
  for (let i = 0; i < 150; i++) {
    const result = await fn();
    if (result) return result;
    await delay(20);
  }
  throw Error("Missing " + name + " " + document.body.textContent.slice(-500));
};
const click = async (text) =>
  (await wait(() => byText(text, "button:enabled"), text)).click();
const book = async () => (await (await fetch("/api/books")).json())[0];
const line = (text) => byText(text, ".line p");
const position = (row) => Number(row.dataset.pos);

// Go through the native setter so React observes the input event.
export function fill(selector, value) {
  const input = q(selector);
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  ).set;
  setter.call(input, value);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
}

function scrollToRow(row) {
  window.scrollY = position(row);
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

export async function mountReader() {
  const src = q('script[type="module"]').getAttribute("src");
  await import(new URL(src.replace(/^\//, ""), dist));
  await wait(() => q(".prose"), "Reader");
  await lastProgress.response;
}

export {
  q,
  click,
  wait,
  select,
  line,
  book,
  scrollToRow,
  position,
  restored,
  lastProgress,
};

// jsdom has no viewport, foreground tab, or layout. Advance only the reader's
// monotonic clock; leave React, network requests and polling on real time.
export function readingClock() {
  let now = 0,
    visible = true,
    focused = true,
    bottom = 1400;
  window.performance.now = () => now;
  document.hasFocus = () => focused;
  Object.defineProperty(document, "visibilityState", {
    get: () => (visible ? "visible" : "hidden"),
  });
  const event = (name) => window.dispatchEvent(new window.Event(name));
  const atEnd = (yes = true) => {
    bottom = yes ? 600 : 1400;
    q(".prose").getBoundingClientRect = () => ({ height: 900, bottom });
    event("resize");
  };
  atEnd(false);
  return {
    atEnd,
    advance(ms, check = true) {
      now += ms;
      if (check) event("resize");
    },
    visible(next) {
      visible = next;
      document.dispatchEvent(new window.Event("visibilitychange"));
    },
    focus(next) {
      focused = next;
      event(next ? "focus" : "blur");
    },
  };
}
