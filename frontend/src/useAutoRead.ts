import { useLayoutEffect, useRef, useState, type RefObject } from "react";
import type { Page } from "./api";

type Visit = {
  key: string;
  elapsed: number;
  through: number;
};

// A visit spans sequential pages, never books, progress versions or chapters.
export function useAutoRead(
  page: Page | undefined,
  reader: RefObject<HTMLElement | null>,
  blocked: boolean,
  aside: boolean,
  onRead: (page: Page) => Promise<boolean>,
) {
  const visit = useRef<Visit | null>(null);
  const stop = useRef<(next?: boolean) => void>(() => {});
  const complete = useRef(onRead);
  const [gap, setGap] = useState(false);
  useLayoutEffect(() => {
    complete.current = onRead;
  });

  useLayoutEffect(() => {
    if (!page || page.book.cursor >= page.chapter_end) {
      visit.current = null;
      setGap(false);
      return;
    }
    const key = [page.book.id, page.book.revision, page.chapter].join(":");
    if (visit.current?.key !== key) {
      visit.current = { key, elapsed: 0, through: page.book.cursor };
    }
    const current = visit.current;
    const skipped = page.start > current.through;
    setGap(skipped);
    if (skipped || blocked) return;

    const threshold = page.read_seconds * 1000;
    const narrow = window.matchMedia?.("(max-width: 840px)");
    let since: number | null = null;
    let timer: number | undefined;
    let stopped = false;
    let saving = false;
    let retried = false;
    let retry: number | undefined;
    const pause = () => {
      if (since !== null) current.elapsed += window.performance.now() - since;
      since = null;
      window.clearTimeout(timer);
    };
    const check = (next = false) => {
      if (stopped || saving || retry !== undefined) return;
      pause();
      if (
        document.visibilityState !== "visible" ||
        !document.hasFocus() ||
        document.activeElement?.closest(".question, .find") ||
        (narrow?.matches && aside)
      )
        return;
      const rect = reader.current?.getBoundingClientRect();
      const atEnd =
        next ||
        (rect &&
          rect.height > 0 &&
          rect.bottom > 0 &&
          rect.bottom <= window.innerHeight + 1);
      if (atEnd) current.through = Math.max(current.through, page.end);
      if (
        atEnd &&
        current.elapsed >= threshold &&
        page.end === page.chapter_end
      ) {
        saving = true;
        void complete.current(page).then((done) => {
          saving = false;
          if (stopped) return;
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
      if (current.elapsed < threshold)
        timer = window.setTimeout(
          check,
          Math.ceil(threshold - current.elapsed),
        );
    };
    const update = () => check();
    const leave = (next = false) => {
      if (next) check(true);
      stopped = true;
      window.clearTimeout(retry);
      pause();
    };
    stop.current = leave;
    check();
    document.addEventListener("visibilitychange", update);
    document.addEventListener("focusin", update);
    document.addEventListener("focusout", update);
    window.addEventListener("pagehide", pause);
    window.addEventListener("blur", pause);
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
      window.removeEventListener("pagehide", pause);
      window.removeEventListener("blur", pause);
      window.removeEventListener("pageshow", update);
      window.removeEventListener("focus", update);
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, [page, reader, blocked, aside]);

  return { gap, stop };
}
