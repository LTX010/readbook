import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, LocateFixed, Search, X } from "lucide-react";
import { api, title, type Page } from "./api";

type Props = {
  page: Page;
  go: (chapter: number) => void;
};

export function Contents({ page, go }: Props) {
  const { book, chapter, unread_chapter } = page;
  const [titles, setTitles] = useState<string[]>();
  const [query, setQuery] = useState("");
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const list = useRef<HTMLElement>(null);
  const current = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    api<{ titles: string[] }>("/" + book.id + "/contents", "GET", undefined, {
      signal: controller.signal,
    })
      .then(({ titles }) => {
        if (!controller.signal.aborted) setTitles(titles);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [book.id, attempt]);

  const term = query.trim().toLowerCase();
  const number = term.match(/^(?:第\s*)?(\d+)\s*章?$/);
  const rows = (titles ?? [])
    .map((name, i) => ({ n: i + 1, name }))
    .filter(({ n, name }) =>
      number ? n === Number(number[1]) : name.toLowerCase().includes(term),
    );
  const locate = () => current.current?.scrollIntoView({ block: "center" });
  useLayoutEffect(() => {
    if (term) {
      if (list.current) list.current.scrollTop = 0;
    } else locate();
  }, [term, titles]);

  return (
    <>
      <div className="contentsInfo">
        <strong>{title(book)}</strong>
        <span>共 {book.chapter_count.toLocaleString()} 章</span>
      </div>
      <form
        className="jump"
        onSubmit={(e) => {
          e.preventDefault();
          if (term && rows.length) go(rows[0].n);
        }}
      >
        <div className="chapterSearch">
          <Search size={17} />
          <input
            ref={input}
            value={query}
            placeholder="搜索章名或输入章号"
            aria-label="搜索章名或输入章号"
            onChange={(e) => setQuery(e.target.value)}
          />
          {query && (
            <button
              type="button"
              aria-label="清空目录搜索"
              onClick={() => {
                setQuery("");
                input.current?.focus();
              }}
            >
              <X size={16} />
            </button>
          )}
        </div>
        <button className="primary" disabled={!term || !rows.length}>
          跳转
        </button>
      </form>
      <div className="contentsTools">
        <span role="status">
          {term ? "匹配 " + rows.length + " 章" : "当前第 " + chapter + " 章"}
        </span>
        <button
          onClick={() => {
            setQuery("");
            locate();
          }}
        >
          <LocateFixed size={15} />
          定位当前章
        </button>
      </div>
      <nav ref={list} className="toc" aria-label="章节列表">
        {failed ? (
          <p>
            目录加载失败{" "}
            <button className="soft" onClick={() => setAttempt(attempt + 1)}>
              重试
            </button>
          </p>
        ) : !titles ? (
          <p>正在加载目录…</p>
        ) : !rows.length ? (
          <p>未找到匹配的章节</p>
        ) : (
          rows.map(({ n, name }) => (
            <button
              key={n}
              ref={n === chapter ? current : null}
              aria-current={n === chapter ? "location" : undefined}
              onClick={() => go(n)}
            >
              <span className="chapterNo">第 {n} 章</span>
              <span className="chapterName" title={name}>
                {name}
              </span>
              {n === chapter ? (
                <small>当前</small>
              ) : (
                (unread_chapter === null || n < unread_chapter) && (
                  <Check size={15} aria-label="已读" />
                )
              )}
            </button>
          ))
        )}
      </nav>
    </>
  );
}
