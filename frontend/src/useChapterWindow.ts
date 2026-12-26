import {
  useLayoutEffect,
  useState,
  useRef,
  type Dispatch,
  type SetStateAction,
} from "react";
import { api, chars, type Page } from "./api";
import {
  readingPoint,
  restorePoint,
  type Reader,
  type ReadingPoint,
} from "./readingPosition";

// One request covers an ordinary chapter. For exceptional chapters, keep the
// visible chunk plus its neighbours, never the entire book, in the DOM.
const CHUNK = 24000;
export const chapterPage = (id: string, params: string, signal?: AbortSignal) =>
  api<Page>(
    "/" + id + "/page?" + params + "&limit=" + CHUNK,
    "GET",
    undefined,
    { signal },
  );

export function useChapterWindow(
  page: Page | undefined,
  reader: Reader,
  setPage: Dispatch<SetStateAction<Page | undefined>>,
  navigating: boolean,
) {
  const anchor = useRef<{ page: Page; point: ReadingPoint } | undefined>(
    undefined,
  );
  const [failure, setFailure] = useState<Page>();
  useLayoutEffect(() => {
    if (!page || navigating || !reader.current) return;
    if (anchor.current?.page === page)
      restorePoint(reader.current, anchor.current.point);
    anchor.current = undefined;
    const before = page.start > page.chapter_start;
    const after = page.end < page.chapter_end;
    if ((!before && !after) || failure === page) return;
    const controller = new AbortController();
    let busy = false;
    async function extend() {
      if (!reader.current || busy || !page) return;
      const rect = reader.current.getBoundingClientRect();
      const above = before && rect.top > -window.innerHeight;
      if (!above && (!after || rect.bottom > window.innerHeight * 2)) return;
      busy = true;
      try {
        const next = await chapterPage(
          page.book.id,
          "start=" + (above ? page.start - 1 : page.end),
          controller.signal,
        );
        if (controller.signal.aborted) return;
        if (
          next.chapter !== page.chapter ||
          next.book.revision !== page.book.revision ||
          (above ? next.end !== page.start : next.start !== page.end)
        )
          throw Error("Chapter changed");
        let start = above ? next.start : page.start,
          end = above ? page.end : next.end;
        let text = above ? next.text + page.text : page.text + next.text;
        if (end - start > 3 * CHUNK) {
          if (above) {
            end = start + 3 * CHUNK;
            text = chars(text)
              .slice(0, 3 * CHUNK)
              .join("");
          } else {
            start += CHUNK;
            text = chars(text).slice(CHUNK).join("");
          }
        }
        const updated = { ...page, start, end, text };
        if (start !== page.start) {
          const point = readingPoint(reader.current);
          if (point) anchor.current = { page: updated, point };
        }
        setPage((current) => (current === page ? updated : current));
      } catch {
        if (!controller.signal.aborted) setFailure(page);
      }
    }
    window.addEventListener("scroll", extend);
    window.addEventListener("resize", extend);
    void extend();
    return () => {
      controller.abort();
      window.removeEventListener("scroll", extend);
      window.removeEventListener("resize", extend);
    };
  }, [page, reader, setPage, navigating, failure]);
  return {
    failed: !!page && failure === page,
    retry: () => setFailure(undefined),
  };
}
