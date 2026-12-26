import { useLayoutEffect, useRef } from "react";
import type { Page } from "./api";
import type { Reader } from "./readingPosition";

// Only save active milliseconds, never a wall-clock start time. Time spent
// away from the reader cannot advance the assistant's authorized prefix.
export const clockKey = (id: string) => "chapter-time:" + id;

export function useAutoRead(
  page: Page | undefined,
  reader: Reader,
  blocked: boolean,
  onRead: (page: Page) => Promise<boolean>,
) {
  const stop = useRef<(next?: boolean) => void>(() => {});
  const complete = useRef(onRead);
  const gap = !!page && page.chapter_start > page.book.cursor;
  useLayoutEffect(() => {
    complete.current = onRead;
  });

  useLayoutEffect(() => {
    if (!page || gap || blocked || page.book.cursor >= page.chapter_end) return;
    const key = clockKey(page.book.id);
    const prefix = page.book.revision + ":" + page.chapter + ":";
    const saved = localStorage.getItem(key);
    const threshold = page.read_seconds * 1000;
    const previous = saved?.startsWith(prefix)
      ? Number(saved.slice(prefix.length))
      : 0;
    let elapsed = previous > 0 && previous <= threshold ? previous : 0;
    let since: number | null = null;
    let timer: number | undefined;
    let stopped = false;
    let saving = false;
    let retried = false;
    let retry: number | undefined;
    function pause() {
      if (since !== null)
        elapsed = Math.min(
          threshold,
          elapsed + window.performance.now() - since,
        );
      since = null;
      window.clearTimeout(timer);
    }
    function save() {
      pause();
      if (!stopped && !saving) localStorage.setItem(key, prefix + elapsed);
    }
    const check = (next = false) => {
      if (stopped || saving || retry !== undefined) return;
      if (
        document.visibilityState !== "visible" ||
        !document.hasFocus() ||
        document.activeElement?.closest(".question,.find")
      ) {
        save();
        return;
      }
      pause();
      const rect = reader.current?.getBoundingClientRect();
      const atEnd =
        next ||
        (rect &&
          rect.height > 0 &&
          rect.bottom > 0 &&
          rect.bottom <= window.innerHeight + 1);
      if (atEnd && page.end === page.chapter_end && elapsed >= threshold) {
        saving = true;
        localStorage.removeItem(key);
        void complete.current(page).then((done) => {
          saving = false;
          if (stopped) return;
          if (!done) save();
          if (done || retried) {
            stopped = true;
            return;
          }
          retried = true;
          retry = window.setTimeout(() => {
            retry = undefined;
            check();
          }, 750);
        });
        return;
      }
      since = window.performance.now();
      if (elapsed < threshold)
        timer = window.setTimeout(check, Math.ceil(threshold - elapsed));
    };
    const update = () => check();
    const leave = (next = false) => {
      if (next) check(true);
      window.clearTimeout(retry);
      save();
      stopped = true;
    };
    stop.current = leave;
    check();
    document.addEventListener("visibilitychange", update);
    document.addEventListener("focusin", update);
    document.addEventListener("focusout", update);
    window.addEventListener("pagehide", save);
    window.addEventListener("blur", save);
    window.addEventListener("pageshow", update);
    window.addEventListener("focus", update);
    window.addEventListener("scroll", update);
    window.addEventListener("resize", update);
    return () => {
      leave();
      stop.current = () => {};
      document.removeEventListener("visibilitychange", update);
      document.removeEventListener("focusin", update);
      document.removeEventListener("focusout", update);
      window.removeEventListener("pagehide", save);
      window.removeEventListener("blur", save);
      window.removeEventListener("pageshow", update);
      window.removeEventListener("focus", update);
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, [page, reader, blocked, gap]);
  return { gap, stop };
}
