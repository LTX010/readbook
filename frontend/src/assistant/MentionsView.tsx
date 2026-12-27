import { ChevronRight } from "lucide-react";
import type { Mentions, Quote, Span } from "../api";

type Props = {
  matches: Mentions;
  anchor: Span | null;
  preview: (span: Span) => void;
  more: () => void;
  loading: boolean;
};

export function MentionsView({
  matches,
  anchor,
  preview,
  more,
  loading,
}: Props) {
  function excerpt(q: Quote, heading: string) {
    return (
      <button className="excerpt" key={q.start} onClick={() => preview(q)}>
        <span className="meta">
          {heading} · 第 {q.line} 行 <ChevronRight size={14} />
        </span>
        <span>
          {q.left}
          <mark>{q.text}</mark>
          {q.right}
        </span>
      </button>
    );
  }
  const other = matches.hits.filter(
    (q) =>
      q.start !== matches.first.start && q.start !== matches.previous?.start,
  );

  return (
    <>
      {excerpt(
        matches.first,
        matches.previous?.start === matches.first.start
          ? "首次 · 此前最近提及"
          : "首次提及",
      )}
      {matches.previous &&
        matches.previous.start !== matches.first.start &&
        excerpt(matches.previous, "此前最近提及")}
      {!matches.previous && <p className="notice">此前未找到相同写法。</p>}
      {other.map((q) =>
        excerpt(q, q.start === anchor?.start ? "当前选区" : "其他提及"),
      )}
      {matches.before !== null && (
        <button className="soft" onClick={more} disabled={loading}>
          加载更早的原文
        </button>
      )}
    </>
  );
}
