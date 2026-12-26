import { useLayoutEffect, useRef, type RefObject } from "react";
import { api, chars, type Page } from "./api";

export type Reader = RefObject<HTMLDivElement | null>;
export type ReadingPoint = { offset: number; top: number };

// The server stores Unicode code points. A DOM range uses UTF-16 offsets.
// Search only the paragraph under the top reading line, even for a long chapter.
const topLine = 88;

function characterTop(node: Text, index: number) {
  const range = document.createRange();
  range.setStart(node, index);
  range.setEnd(node, index + 1);
  return range.getBoundingClientRect().top;
}

function firstRow(reader: HTMLElement) {
  const rows = reader.children;
  let lo = 0,
    hi = rows.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    const row = rows[mid].firstElementChild!;
    if (row.getBoundingClientRect().bottom > topLine) hi = mid;
    else lo = mid + 1;
  }
  return rows[lo]?.firstElementChild as HTMLElement | undefined;
}

export function readingPoint(
  reader: HTMLElement | null,
): ReadingPoint | undefined {
  if (!reader) return;
  const row = firstRow(reader);
  if (!row) return;
  let offset = Number(row.dataset.pos);
  const top = row.getBoundingClientRect().top;
  if (!Number.isFinite(top) || top >= topLine) return { offset, top };
  for (const span of row.children) {
    const node = span.firstChild as Text;
    if (!node) continue;
    if (span.getBoundingClientRect().bottom <= topLine) {
      offset += chars(node.data).length;
      continue;
    }
    let lo = 0,
      hi = node.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (characterTop(node, mid) < topLine - 1) lo = mid + 1;
      else hi = mid;
    }
    if (lo === node.length) lo--;
    if (lo > 0 && /[\uDC00-\uDFFF]/.test(node.data[lo])) lo--;
    return {
      offset: offset + chars(node.data.slice(0, lo)).length,
      top: characterTop(node, lo),
    };
  }
  return { offset: Number(row.dataset.pos), top };
}

export function visiblePosition(reader: HTMLElement | null, start: number) {
  const first = reader?.firstElementChild?.firstElementChild;
  if (window.scrollY === 0 && first && first.getBoundingClientRect().bottom > 0)
    return start;
  return readingPoint(reader)?.offset;
}

export function restorePoint(reader: HTMLElement, point: ReadingPoint) {
  const rows = reader.querySelectorAll<HTMLElement>("[data-pos]");
  const row = Array.from(rows)
    .reverse()
    .find((el) => Number(el.dataset.pos) <= point.offset);
  if (!row) return;
  let remaining = point.offset - Number(row.dataset.pos);
  if (!remaining && point.top === topLine) {
    row.scrollIntoView({ block: "start" });
    return;
  }
  for (const span of row.children) {
    const node = span.firstChild as Text;
    if (!node) continue;
    const text = chars(node.data);
    if (remaining < text.length) {
      const index = text.slice(0, remaining).join("").length;
      window.scrollBy(0, characterTop(node, index) - point.top);
      return;
    }
    remaining -= text.length;
  }
  window.scrollBy(0, row.getBoundingClientRect().top - point.top);
}

export function useReadingPosition(page: Page | undefined, reader: Reader) {
  const restoreOffset = useRef<number | null>(null);
  const flush = useRef<() => Promise<unknown> | undefined>(() => undefined);
  const segmentStart = useRef(0);
  const restoredY = useRef<number | null>(null);
  const book = page?.book;
  useLayoutEffect(() => {
    if (!page) return;
    segmentStart.current = page.start;
    const offset = restoreOffset.current;
    if (offset !== null) {
      restoreOffset.current = null;
      window.scrollTo(0, 0);
      if (offset > page.start && reader.current)
        restorePoint(reader.current, { offset, top: topLine });
      // Reflow may wrap a saved character onto a different line. Do not replace
      // that exact offset with the start of the line on a programmatic scroll.
      restoredY.current = window.scrollY;
    }
  }, [page, reader]);

  // Prefetching changes the rendered text, not the reading session. Keep any
  // pending viewport save alive until the navigation or progress version changes.
  useLayoutEffect(() => {
    if (!book) return;
    const { id, revision } = book;
    let timer: number | undefined;
    let pending: Promise<unknown> | undefined;
    function write() {
      if (timer === undefined) return pending;
      window.clearTimeout(timer);
      timer = undefined;
      const view_offset = visiblePosition(reader.current, segmentStart.current);
      if (view_offset === undefined) return pending;
      pending = api(
        "/" + id + "/progress",
        "PATCH",
        { view_offset, revision },
        { keepalive: true },
      ).catch(() => {});
      return pending;
    }
    flush.current = write;
    function save() {
      if (restoredY.current === window.scrollY) return;
      restoredY.current = null;
      window.clearTimeout(timer);
      timer = window.setTimeout(write, 250);
    }
    function hidden() {
      if (document.visibilityState === "hidden") write();
    }
    window.addEventListener("scroll", save);
    window.addEventListener("pagehide", write);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      window.removeEventListener("scroll", save);
      window.removeEventListener("pagehide", write);
      document.removeEventListener("visibilitychange", hidden);
      window.clearTimeout(timer);
      flush.current = () => undefined;
    };
  }, [book, reader]);
  return { restoreOffset, flush };
}
