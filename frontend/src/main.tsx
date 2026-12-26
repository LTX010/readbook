import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  ReactNode,
  useCallback,
} from "react";
import { createRoot } from "react-dom/client";
import {
  BookOpen,
  Library,
  ChevronLeft,
  ChevronRight,
  Upload,
  X,
  Trash2,
  List,
  BookmarkCheck,
  Type,
  PanelRight,
  MessageCircleQuestion,
  Plus,
  Minus,
  Check,
  ShieldCheck,
  FileText,
} from "lucide-react";
import {
  api,
  ApiError,
  Book,
  Page,
  Span,
  Quote,
  Position,
  title,
  chars,
  progress,
} from "./api";
import { useAutoRead } from "./useAutoRead";
import { Contents } from "./Contents";
import { Assistant } from "./Assistant";
import "./style.css";

type Modal = "library" | "contents" | "delete" | "source" | "type" | "import";

function Dialog({
  children,
  heading,
  close,
  className,
}: {
  children: ReactNode;
  heading: string;
  close: () => void;
  className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    // Close before unmount so the browser can restore focus to the source.
    return () => dialog.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={className}
      aria-label={heading}
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <section>
        <div className="dialogHead">
          <h2>{heading}</h2>
          <button aria-label="关闭" className="icon" onClick={close}>
            <X size={20} />
          </button>
        </div>
        {children}
      </section>
    </dialog>
  );
}

const cnTitle =
  /^\s*(第\s*[0-9零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾]+\s*[章节回卷]|chapter\s+\d+)\s*(.*)$/i;

function visiblePosition(reader: HTMLElement | null, start: number) {
  if (!reader) return;
  const rows = reader.querySelectorAll<HTMLElement>("[data-pos]");
  for (const row of rows) {
    if (row.getBoundingClientRect().bottom > 100) {
      if (row === rows[0] && window.scrollY === 0) return start;
      return Number(row.dataset.pos);
    }
  }
}

const narrowScreen = window.matchMedia?.("(max-width: 840px)");

function App() {
  const [page, setPage] = useState<Page>();
  const [books, setBooks] = useState<Book[]>([]);
  const [ready, setReady] = useState(false);
  const [anchor, updateAnchor] = useState<Span | null>(null);
  const [openAside, setAside] = useState(false);
  const [modal, updateModal] = useState<Modal>();
  const [remove, setRemove] = useState<Book>();
  const [source, setSource] = useState<Quote & Position>();
  const [navigating, setNavigating] = useState(false);
  const [corrected, setCorrected] = useState<Page>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [size, setSize] = useState(
    Number(localStorage.getItem("text-size")) || 20,
  );
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("assistant-collapsed") === "true",
  );
  const mobileButton = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!openAside || !narrowScreen) return;
    const trigger = mobileButton.current;
    panel.current
      ?.querySelector<HTMLElement>(".closeAside")
      ?.focus({ preventScroll: true });
    const close = () => setAside(false);
    narrowScreen.addEventListener("change", close);
    return () => {
      narrowScreen.removeEventListener("change", close);
      if (narrowScreen.matches) trigger?.focus({ preventScroll: true });
    };
  }, [openAside]);
  const readingAnchor = useRef<{ row: HTMLElement; top: number } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const reading = useRef<HTMLDivElement>(null);
  const restoreOffset = useRef<number | null>(null);
  const request = useRef(0);
  // Chapter navigation must read the revision committed by a pending mark.
  const pendingProgress = useRef(new Map<string, Promise<Book>>());
  const dialog = useRef(0);
  const book = page?.book;
  const controller = useRef<BroadcastChannel | null>(null);
  // A preview belongs to the selection and dialog that requested it.
  const setAnchor = (next: Span | null) => {
    dialog.current++;
    updateAnchor(next);
  };
  const setModal = (next?: Modal) => {
    dialog.current++;
    updateModal(next);
    if (next !== "source") setSource(undefined);
  };
  const hide = () => setModal();
  const clear = () => {
    setAnchor(null);
    hide();
    window.getSelection()?.removeAllRanges();
  };
  const fail = useCallback((e: unknown) => {
    if (e instanceof ApiError && [404, 409].includes(e.status)) {
      location.reload();
      return;
    }
    setError(
      e instanceof ApiError ? e.message : "本地服务连接失败，请稍后重试",
    );
  }, []);
  useEffect(() => {
    if (!error) return;
    const t = setTimeout(() => setError(""), 4000);
    return () => clearTimeout(t);
  }, [error]);
  async function load(
    b: Book,
    params = "start=" + b.view_offset,
    preserve: Span | null = null,
    correction = false,
  ) {
    auto.stop.current();
    const id = ++request.current;
    setNavigating(true);
    clear();
    setAside(false);
    try {
      const pending = pendingProgress.current.get(b.id);
      if (pending) {
        await pending;
        if (id !== request.current) return;
      }
      const p = await api<Page>("/" + b.id + "/page?" + params);
      if (id !== request.current) return;
      const viewedAt = params.startsWith("start=")
        ? Number(params.slice(6))
        : p.start;
      restoreOffset.current = viewedAt;
      setCorrected(correction ? p : undefined);
      setPage(p);
      setNavigating(false);
      setAnchor(preserve);
      setAside(!!preserve && !!narrowScreen?.matches);
      setReady(true);
      document.title = title(p.book) + " · 前情";
      if (
        viewedAt !== p.book.view_offset ||
        !p.book.touched ||
        book?.id !== b.id
      ) {
        await api("/" + b.id + "/progress", "PATCH", {
          revision: p.book.revision,
          view_offset: viewedAt,
        });
      }
    } catch (e) {
      if (id === request.current) {
        setNavigating(false);
        fail(e);
      }
    }
  }
  async function init() {
    try {
      const all = await api<Book[]>("");
      setBooks(all);
      if (all.length) await load(all[0]);
      else {
        setReady(true);
        setPage(undefined);
      }
    } catch (e) {
      fail(e);
    }
  }
  useEffect(() => {
    init();
  }, []);
  useEffect(() => {
    const channel = new BroadcastChannel("chapterwise");
    channel.onmessage = (e) => {
      if (book?.id === e.data) location.reload();
    };
    controller.current = channel;
    return () => channel.close();
  }, [book?.id]);

  useLayoutEffect(() => {
    if (!page) return;
    const {
      book: { id, revision },
      start,
    } = page;
    // Restore only after the new page's paragraphs are mounted.
    const offset = restoreOffset.current;
    if (offset !== null) {
      restoreOffset.current = null;
      window.scrollTo(0, 0);
      if (offset > start && reading.current) {
        const target = [
          ...reading.current.querySelectorAll<HTMLElement>("[data-pos]"),
        ]
          .reverse()
          .find((row) => Number(row.dataset.pos) <= offset);
        target?.scrollIntoView({ block: "start" });
      }
    }
    let timer: number | undefined;
    function flush() {
      if (timer === undefined) return;
      window.clearTimeout(timer);
      timer = undefined;
      const view_offset = visiblePosition(reading.current, start);
      if (view_offset !== undefined)
        api(
          "/" + id + "/progress",
          "PATCH",
          { view_offset, revision },
          { keepalive: true },
        ).catch(() => {});
    }
    function save() {
      window.clearTimeout(timer);
      timer = window.setTimeout(flush, 250);
    }
    function onVisibilityChange() {
      if (document.visibilityState === "hidden") flush();
    }
    window.addEventListener("scroll", save);
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.removeEventListener("scroll", save);
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.clearTimeout(timer);
    };
  }, [page]);

  // Restore the new viewport before the first chapter-end measurement.
  const auto = useAutoRead(
    page,
    reading,
    !!modal || navigating || corrected === page,
    openAside,
    completeChapter,
  );

  async function library() {
    const id = ++dialog.current;
    try {
      const all = await api<Book[]>("");
      if (id !== dialog.current) return;
      setBooks(all);
      setModal("library");
    } catch (e) {
      if (id === dialog.current) fail(e);
    }
  }
  async function upload(file?: File) {
    if (!file || loading) return;
    if (
      file.size > 50 * 1024 * 1024 ||
      !file.name.toLowerCase().endsWith(".txt")
    ) {
      setError("请选择 50 MiB 以内的 UTF-8 TXT 文件");
      return;
    }
    setLoading(true);
    try {
      const data = new FormData();
      data.append("file", file);
      const b = await api<Book>("", "POST", data);
      await load(b);
    } catch (e) {
      fail(e);
    } finally {
      setLoading(false);
    }
  }
  async function destroy() {
    if (!remove) return;
    try {
      await api("/" + remove.id, "DELETE");
      controller.current?.postMessage(remove.id);
      if (book?.id === remove.id) {
        clear();
        setPage(undefined);
        await init();
      } else await library();
    } catch (e) {
      fail(e);
    }
  }
  function saveProgress(
    b: Book,
    change: { auto_chapter: number; view_offset?: number },
  ): Promise<Book & { read_position: Position }>;
  function saveProgress(
    b: Book,
    change: { confirm: true; cursor: number },
  ): Promise<Book>;
  function saveProgress(b: Book, change: object) {
    const write = api<Book>(
      "/" + b.id + "/progress",
      "PATCH",
      {
        revision: b.revision,
        ...change,
      },
      { keepalive: true },
    ).finally(() => pendingProgress.current.delete(b.id));
    pendingProgress.current.set(b.id, write);
    return write;
  }

  async function completeChapter(current: Page) {
    const previous = current.book;
    if (pendingProgress.current.has(previous.id)) return false;
    const id = request.current;
    try {
      const updated = await saveProgress(previous, {
        auto_chapter: current.chapter,
        view_offset: visiblePosition(reading.current, current.start),
      });
      controller.current?.postMessage(previous.id);
      if (id !== request.current) return true;
      // Keep the viewport in place. Only the assistant's authorized scope changes.
      setPage({
        ...current,
        book: updated,
        read_position: updated.read_position,
        unread_chapter:
          updated.cursor === updated.n_chars ? null : current.chapter + 1,
      });
      return true;
    } catch (e) {
      if (id === request.current) fail(e);
      // Only retry transient failures while the same view is active.
      return (
        id !== request.current || (e instanceof ApiError && e.status < 500)
      );
    }
  }

  async function rollback(end: number) {
    if (
      !book ||
      !page ||
      end >= book.cursor ||
      pendingProgress.current.has(book.id)
    )
      return;
    const keep = anchor && anchor.end <= end ? anchor : null;
    const id = ++request.current;
    auto.stop.current();
    setNavigating(true);
    clear();
    setAside(false);
    try {
      const b = await saveProgress(book, {
        confirm: true,
        cursor: end,
      });
      controller.current?.postMessage(book.id);
      if (id !== request.current) return;
      await load(b, undefined, keep, true);
    } catch (e) {
      if (id !== request.current) return;
      fail(e);
      await init();
    }
  }
  async function preview(span: Span) {
    if (!book) return;
    const id = ++dialog.current;
    try {
      const data = await api<Quote & Position>(
        "/" +
          book.id +
          "/source?revision=" +
          book.revision +
          "&start=" +
          span.start +
          "&end=" +
          span.end,
      );
      if (id === dialog.current) {
        setSource(data);
        setModal("source");
      }
    } catch (e) {
      if (id === dialog.current) fail(e);
    }
  }
  function select() {
    const selection = window.getSelection();
    if (!selection?.rangeCount || selection.isCollapsed || !page) return;
    const range = selection.getRangeAt(0);
    if (!reading.current?.contains(range.commonAncestorContainer)) return;
    function offset(node: Node, n: number) {
      const el = (
        node.nodeType === Node.TEXT_NODE
          ? node.parentElement
          : (node as HTMLElement)
      )?.closest<HTMLElement>("[data-pos]");
      if (!el) return -1;
      const before = document.createRange();
      before.selectNodeContents(el);
      before.setEnd(node, n);
      return Number(el.dataset.pos) + chars(before.toString()).length;
    }
    const start = offset(range.startContainer, range.startOffset);
    const end = offset(range.endContainer, range.endOffset);
    if (start < 0 || end <= start) return;
    if (end - start > 24 || /\s/.test(selection.toString())) {
      setAnchor(null);
      return;
    }
    setAnchor({ start, end });
    if (narrowScreen?.matches) setAside(true);
  }
  const lines = page?.text.split("\n") || [];
  const heading =
    page?.paragraph === 1 && lines[0]?.length <= 88
      ? lines[0]?.match(cnTitle)
      : null;
  let cumulative = page?.start || 0;
  const rows = lines.map((text, i) => {
    const start = cumulative;
    const end = start + chars(text).length;
    cumulative = end + 1;
    return { text, start, end, i };
  });
  const contentsButton = (
    <button
      className="navBtn"
      aria-haspopup="dialog"
      onClick={() => setModal("contents")}
    >
      <List size={18} />
      目录
    </button>
  );
  const homeImport = (
    <button
      className="primary"
      aria-label="导入 TXT"
      onClick={() => setModal("import")}
    >
      <Upload size={16} />
      <span>导入 TXT</span>
    </button>
  );
  function toggleAssistant() {
    if (narrowScreen?.matches) {
      setAside(false);
      return;
    }
    // Keep the visible paragraph in place as the reading column changes width.
    const row =
      reading.current &&
      Array.from(
        reading.current.querySelectorAll<HTMLElement>("[data-pos]"),
      ).find((item) => item.getBoundingClientRect().bottom > 100);
    if (row && window.scrollY > 0)
      readingAnchor.current = { row, top: row.getBoundingClientRect().top };
    localStorage.setItem("assistant-collapsed", String(!collapsed));
    setCollapsed(!collapsed);
  }
  useLayoutEffect(() => {
    const anchor = readingAnchor.current;
    if (anchor) {
      window.scrollBy(0, anchor.row.getBoundingClientRect().top - anchor.top);
      readingAnchor.current = null;
    }
  }, [collapsed]);
  return (
    <>
      <header className="top" inert={openAside}>
        <div className="shell bar">
          <button className="brand" onClick={library} aria-label="前情书架">
            <BookOpen size={24} strokeWidth={2} />
            <b>前情</b>
          </button>
          <div className="divider" />
          <button className="navBtn" onClick={library}>
            <Library size={17} />
            书架
          </button>
          {book && (
            <>
              <ChevronRight className="crumb" size={14} />
              <span className="bookName">{title(book)}</span>
            </>
          )}
          <div className="space" />
          {book && (
            <button
              className="icon textbtn"
              onClick={() => setModal("type")}
              aria-label="字号设置"
            >
              Aa
            </button>
          )}
          {book && (
            <button
              className="navBtn desktopAgent"
              aria-controls="reader-assistant"
              aria-expanded={!collapsed}
              onClick={toggleAssistant}
            >
              <PanelRight size={18} />
              前情助手
            </button>
          )}
          {book && (
            <button
              className="navBtn mobileAgent"
              ref={mobileButton}
              aria-label="前情助手"
              aria-controls="reader-assistant"
              aria-expanded={openAside}
              onClick={() => setAside(true)}
            >
              <MessageCircleQuestion size={20} />
              <span>前情助手</span>
            </button>
          )}
          {homeImport}
        </div>
      </header>
      <input
        hidden
        ref={input}
        type="file"
        accept=".txt,text/plain"
        onChange={(e) => {
          upload(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      {page && book ? (
        <main className={"shell layout" + (collapsed ? " solo" : "")}>
          <div className="reader" inert={openAside}>
            <div className="readerBar">
              {contentsButton}
              <span className="count">
                第 {page.chapter} 章 <em>/</em> 共 {book.chapter_count} 章
              </span>
              {auto.gap ? (
                <button
                  className="resumeRead"
                  onClick={() => load(book, "start=" + book.cursor)}
                >
                  继续读第 {page.unread_chapter} 章
                </button>
              ) : (
                <span className="readState">
                  {book.cursor >= page.chapter_end ? (
                    <>
                      <BookmarkCheck size={15} /> 已读
                    </>
                  ) : corrected === page ? (
                    "已回退"
                  ) : (
                    "读到章末自动记录"
                  )}
                </span>
              )}
            </div>
            <article>
              <h1 className="chapter">{heading?.[2]?.trim() || title(book)}</h1>
              <div
                ref={reading}
                className="prose"
                style={{ fontSize: size }}
                onMouseUp={select}
                onTouchEnd={() => setTimeout(select, 100)}
                onKeyUp={select}
              >
                {rows.map(({ text, start, end, i }) => {
                  if (!text.trim() || (i === 0 && heading)) return null;
                  const cuts = [
                    ...new Set(
                      [
                        start,
                        end,
                        anchor?.start ?? -1,
                        anchor?.end ?? -1,
                        book.cursor,
                      ].filter((x) => x >= start && x <= end),
                    ),
                  ].sort((a, b) => a - b);
                  return (
                    <div className="line" key={i}>
                      <p data-pos={start}>
                        {cuts.slice(1).map((to, k) => {
                          const from = cuts[k];
                          return (
                            <span
                              key={from}
                              className={
                                (anchor &&
                                from >= anchor.start &&
                                to <= anchor.end
                                  ? "selected "
                                  : "") + (book.cursor === to ? "stop" : "")
                              }
                            >
                              {chars(text)
                                .slice(from - start, to - start)
                                .join("")}
                            </span>
                          );
                        })}
                      </p>
                    </div>
                  );
                })}
              </div>
              <div className="pageProgress">{progress(book)}% 已读</div>
              <div className="pageNav">
                <button
                  disabled={!page.start}
                  onClick={() => load(book, "start=" + (page.start - 1))}
                >
                  <ChevronLeft size={17} />
                  上一页
                </button>
                {contentsButton}
                <button
                  disabled={page.end === book.n_chars}
                  onClick={() => {
                    auto.stop.current(true);
                    void load(book, "start=" + page.end);
                  }}
                >
                  下一页
                  <ChevronRight size={17} />
                </button>
              </div>
            </article>
          </div>
          {openAside && (
            <div className="veil" onClick={() => setAside(false)} />
          )}
          <div
            id="reader-assistant"
            ref={panel}
            role={openAside ? "dialog" : undefined}
            aria-modal={openAside || undefined}
            aria-label={openAside ? "前情助手" : undefined}
            onKeyDown={(e) => {
              if (openAside && e.key === "Escape") setAside(false);
            }}
            className={"asideWrap" + (openAside ? " show" : "")}
          >
            <Assistant
              key={book.id + ":" + book.revision}
              page={page}
              anchor={anchor}
              setAnchor={setAnchor}
              preview={preview}
              rollback={rollback}
              gap={auto.gap}
              fail={fail}
              close={toggleAssistant}
            />
          </div>
        </main>
      ) : ready ? (
        <div className="empty">
          <BookOpen size={48} />
          <h2>书架还是空的</h2>
          <p>导入一本小说，开始阅读。</p>
          {homeImport}
        </div>
      ) : (
        <div className="empty">正在打开书籍…</div>
      )}

      {modal === "library" && (
        <Dialog heading="我的书架" close={hide}>
          {books.map((b) => (
            <div className="shelfItem" key={b.id}>
              <button onClick={() => load(b)}>
                <span className="mini">
                  <BookOpen size={22} />
                </span>
                <div>
                  {title(b)}
                  <small>
                    {b.chapter_count} 章　·　{b.n_chars.toLocaleString()}{" "}
                    字　·　{progress(b)}% 已读
                  </small>
                </div>
                {book?.id === b.id && <Check size={16} />}
              </button>
              <button
                className="icon"
                aria-label={"移除" + title(b)}
                onClick={() => {
                  setRemove(b);
                  setModal("delete");
                }}
              >
                <Trash2 size={16} />
              </button>
            </div>
          ))}
          <div className="actions">{homeImport}</div>
        </Dialog>
      )}
      {modal === "import" && (
        <Dialog heading="导入本地小说" close={hide}>
          <button
            disabled={loading}
            className="drop"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              upload(e.dataTransfer.files[0]);
            }}
            onClick={() => input.current?.click()}
          >
            <FileText size={36} />
            <b>{loading ? "正在导入…" : "选择或拖入 TXT 文件"}</b>UTF-8 编码 ·
            最大 50 MiB
          </button>
          <p className="privacy">
            <ShieldCheck size={17} />
            书籍与阅读进度仅保存在本机。
          </p>
        </Dialog>
      )}
      {modal === "delete" && remove && (
        <Dialog heading="从书架移除？" close={hide}>
          <p>
            将移除《{title(remove)}》的本地副本、进度与分析记录。原 TXT
            文件保留。
          </p>
          <div className="actions">
            <button onClick={hide}>取消</button>
            <button className="primary danger" onClick={destroy}>
              确认移除
            </button>
          </div>
        </Dialog>
      )}
      {modal === "source" && source && (
        <Dialog
          heading={
            "第 " + source.chapter + " 章 · 第 " + source.paragraph + " 段"
          }
          close={hide}
        >
          <p className="original">
            {source.left}
            <mark>{source.text}</mark>
            {source.right}
          </p>
        </Dialog>
      )}
      {modal === "type" && (
        <Dialog heading="阅读字号" close={hide}>
          <div className="typeRow">
            <Type size={20} />
            <button
              className="icon"
              aria-label="减小字号"
              disabled={size <= 14}
              onClick={() => {
                setSize(size - 1);
                localStorage.setItem("text-size", String(size - 1));
              }}
            >
              <Minus />
            </button>
            {size} px
            <button
              className="icon"
              aria-label="增大字号"
              disabled={size >= 30}
              onClick={() => {
                setSize(size + 1);
                localStorage.setItem("text-size", String(size + 1));
              }}
            >
              <Plus />
            </button>
          </div>
          <p className="original" style={{ fontSize: size }}>
            一页一页，读到哪里，记到哪里。
          </p>
        </Dialog>
      )}
      {modal === "contents" && book && page && (
        <Dialog heading="目录" close={hide} className="contentsPanel">
          <Contents page={page} go={(n) => load(book, "chapter=" + n)} />
        </Dialog>
      )}
      {error && (
        <div
          role="alert"
          className="toast"
          popover="manual"
          ref={(el) => {
            if (el && !el.matches(":popover-open")) el.showPopover();
          }}
        >
          {error}
        </div>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
