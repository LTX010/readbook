import { useLayoutEffect, useState } from "react";
import type { Page } from "./api";
import type { Reader } from "./readingPosition";

const charsPerMinute = 500;
export function ChapterMeter({ page, reader }: { page: Page; reader: Reader }) {
  const [position, setPosition] = useState(page.start);
  useLayoutEffect(() => {
    const element = reader.current;
    if (!element) return;
    const update = () => {
      const rect = element.getBoundingClientRect();
      if (!rect.height) return;
      const fraction = Math.min(
        1,
        Math.max(0, (window.innerHeight - rect.top) / rect.height),
      );
      setPosition(page.start + Math.floor(fraction * (page.end - page.start)));
    };
    const observer = window.ResizeObserver && new ResizeObserver(update);
    observer?.observe(element);
    window.addEventListener("scroll", update);
    window.addEventListener("resize", update);
    update();
    return () => {
      observer?.disconnect();
      window.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
    };
  }, [page, reader]);
  const remaining = Math.max(0, page.chapter_end - position);
  const minutes = Math.ceil(remaining / charsPerMinute);
  return (
    <span className="chapterMeter" title="按每分钟约 500 字估算">
      <span className="chapterIndex">第 {page.chapter} 章 ·&nbsp;</span>
      {minutes ? "约 " + minutes + " 分钟" : "已到章末"}
      <progress
        aria-label="本章浏览位置"
        value={Math.max(0, position - page.chapter_start)}
        max={page.chapter_end - page.chapter_start}
      />
    </span>
  );
}
