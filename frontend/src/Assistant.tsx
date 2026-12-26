import { useState, useEffect, useRef, FormEvent } from "react";
import {
  ArrowUp,
  ChevronRight,
  Search,
  Network,
  Quote as QuoteIcon,
  Sparkles,
  BookOpen,
  X,
  BookmarkCheck,
  ShieldCheck,
  MessageCircleQuestion,
  LoaderCircle,
} from "lucide-react";
import {
  api,
  Answer,
  Mentions,
  Analysis,
  Quote,
  Span,
  Relation,
  Page,
  ApiError,
} from "./api";
import { BookDrawing } from "./Illustrations";

type Props = {
  page: Page;
  anchor: Span | null;
  setAnchor: (s: Span | null) => void;
  mark: (end: number) => void;
  preview: (s: Span) => void;
  fail: (e: unknown) => void;
  close: () => void;
};

const labels: Record<string, string> = {
  QUOTE: "原文",
  GUESS: "猜测",
  SELF_REPORT: "自述",
  REPORTED: "转述",
  GIVE: "交付",
  HELP: "帮助",
  WITH: "同行",
  SELF_ID: "自称",
};
const intents = ["原文", "问前文", "关系"];
const suggestions = [
  "第一次出现在哪里？",
  "上次在什么地方提到？",
  "和谁有关系？",
  "和谁有来往？对方第一次出现在哪？",
];
const operations: Record<string, string> = {
  check_scope: "检查已读边界",
  mentions: "定位提及",
  source: "取原文",
  relations: "查询关系",
  search: "检索片段",
  verify: "核对出处",
  select: "选择证据",
  first: "查首次提及",
  previous: "查上次提及",
  plan: "选择工具",
  fallback: "转为本地检索",
};

function ToolTrace({ answer }: { answer: Answer }) {
  const steps = answer.steps ?? [];
  const mode = answer.engine === "rules" ? "本地规则检索" : "模型检索";
  return (
    <details className="notice toolTrace">
      <summary>
        {mode} · {steps.length} 次查找
      </summary>
      {answer.fallback && (
        <div>
          {answer.fallback === "timeout" ? "模型超时" : "模型未能完成查找"}
          ，已重新用本地规则检索。
        </div>
      )}
      {steps.length > 0 ? (
        <ol>
          {steps.map((step, index) => {
            const origin = steps.findIndex((s) => s.ids.includes(step.source));
            return (
              <li key={index}>
                {origin >= 0 ? `沿第 ${origin + 1} 步线索` : "从选区"}
                {operations[step.tool]} · {step.ids.length} 条原文
              </li>
            );
          })}
        </ol>
      ) : (
        answer.tools.map((t) => operations[t]).join(" → ")
      )}
    </details>
  );
}

export function Assistant({
  page,
  anchor,
  setAnchor,
  mark,
  preview,
  fail,
  close,
}: Props) {
  const { book, read_position } = page;
  const key = "/" + book.id;
  const revision = book.revision;
  const [tab, setTab] = useState(0);
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [missing, setMissing] = useState(false);
  const [matches, setMatches] = useState<Mentions>();
  const [relations, setRelations] = useState<Relation[]>([]);
  const [answer, setAnswer] = useState<Answer>();
  const [analysis, setAnalysis] = useState<Analysis>();
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);
  const search = useRef(0);
  useEffect(
    () => () => {
      search.current++;
    },
    [],
  );
  const selected = anchor && anchor.end <= book.cursor ? anchor : null;
  const call = <T,>(name: string, body: object = {}) =>
    api<T>(key + "/" + name, "POST", {
      revision,
      selection: selected,
      ...body,
    });
  useEffect(() => {
    let current = true;
    const poll = () =>
      api<Analysis>(key + "/analysis?revision=" + revision)
        .then((d) => {
          if (current) setAnalysis(d);
        })
        .catch((e) => {
          if (current && e instanceof ApiError) fail(e);
        });
    poll();
    const timer = setInterval(poll, 3500);
    return () => {
      current = false;
      clearInterval(timer);
    };
  }, [book.id, revision]);

  useEffect(() => {
    const id = ++request.current;
    search.current++;
    setAnswer(undefined);
    setBusy(false);
    setMatches(undefined);
    setRelations([]);
    setInput("");
    setQuery("");
    setTab(0);
    setMissing(false);
    setLoading(false);
    if (!selected) return;
    setLoading(true);
    call<Mentions>("mentions")
      .then((data) => {
        if (request.current === id) {
          setMatches(data);
          setInput(data.term);
        }
      })
      .catch((e) => {
        if (request.current === id) fail(e);
      })
      .finally(() => {
        if (request.current === id) setLoading(false);
      });
    return () => {
      request.current++;
    };
  }, [anchor, book.id, revision]);

  useEffect(() => {
    if (!selected || tab !== 2) return;
    let current = true;
    call<{ items: Relation[] }>("relations")
      .then((r) => {
        if (current) setRelations(r.items);
      })
      .catch((e) => {
        if (current) fail(e);
      });
    return () => {
      current = false;
    };
  }, [tab, selected, analysis?.done]);

  async function find(e: FormEvent) {
    e.preventDefault();
    if (!input.trim()) return;
    const id = ++search.current;
    try {
      const data = await api<{ selection: Span | null }>(
        key + "/find",
        "POST",
        { term: input.trim(), revision },
      );
      if (search.current !== id) return;
      if (data.selection) setAnchor(data.selection);
      else setMissing(true);
    } catch (e) {
      if (search.current === id) fail(e);
    }
  }

  async function ask(question: string) {
    if (!analysis || !question.trim() || busy) return;
    const id = request.current;
    setBusy(true);
    setQuery(question);
    setAnswer(undefined);
    try {
      const result = await call<Answer>("ask", { question });
      if (request.current === id) setAnswer(result);
    } catch (e) {
      if (request.current === id) fail(e);
    } finally {
      if (request.current === id) setBusy(false);
    }
  }
  async function more() {
    if (!matches) return;
    const id = request.current;
    setLoading(true);
    try {
      const r = await call<Mentions>("mentions", { before: matches.before });
      if (request.current === id)
        setMatches({ ...r, hits: matches.hits.concat(r.hits) });
    } catch (e) {
      if (request.current === id) fail(e);
    } finally {
      if (request.current === id) setLoading(false);
    }
  }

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
  const other =
    matches?.hits.filter(
      (q) =>
        q.start !== matches.first.start && q.start !== matches.previous?.start,
    ) ?? [];
  const pending = analysis && analysis.done + analysis.failed < analysis.total;
  return (
    <aside className="assistant">
      <div className="asideTitle">
        <span className="spark">
          <Sparkles size={19} />
        </span>
        <h2>前情助手</h2>
        <span className="badge">
          <ShieldCheck size={14} /> 仅限已读
        </span>
        <button
          aria-label="收起助手"
          className="icon closeAside"
          onClick={close}
        >
          <X size={19} />
        </button>
      </div>
      <div className="bounds">
        <BookmarkCheck size={17} />
        <span>
          {read_position
            ? "已读至第 " +
              read_position.chapter +
              " 章 · 第 " +
              read_position.paragraph +
              " 段"
            : "还未设置已读位置"}
        </span>
        {book.cursor > 0 && <button onClick={() => mark(0)}>重置</button>}
      </div>
      <form className="find" onSubmit={find}>
        <Search size={18} />
        <input
          value={input}
          placeholder="在已读原文中查找…"
          aria-label="查找已读原文"
          maxLength={24}
          onChange={(e) => {
            setInput(e.target.value);
            setMissing(false);
          }}
        />
        {input && (
          <button
            aria-label="清空查找"
            type="button"
            onClick={() => {
              setInput("");
              setMissing(false);
              setAnchor(null);
            }}
          >
            <X size={16} />
          </button>
        )}
        <button className="findGo" disabled={!input.trim()}>
          查找
        </button>
      </form>
      {missing && (
        <div className="notice">
          {book.cursor
            ? "已读部分未找到这个写法。"
            : "请先将读过的段落标为已读。"}
        </div>
      )}
      <div className="tabs">
        {[BookOpen, MessageCircleQuestion, Network].map((Icon, i) => (
          <button key={i} aria-pressed={tab === i} onClick={() => setTab(i)}>
            <Icon size={16} />
            {intents[i]}
          </button>
        ))}
      </div>
      <div className="results" aria-live="polite">
        {!matches ? (
          <div className="onboard">
            <BookDrawing />
            {loading ? (
              <h3>正在查找…</h3>
            ) : anchor && !selected ? (
              <>
                <h3>选区超出已读范围</h3>
                <p>确认读到这里后，才能查看相关前情。</p>
                <button className="soft" onClick={() => mark(anchor.end)}>
                  标记至选区末尾
                </button>
              </>
            ) : (
              <>
                <h3>
                  {["划选文字，回看前情", "围绕原文提问", "查看人物关系"][tab]}
                </h3>
                <p>
                  {
                    [
                      "选中正文中的人名或线索，查看它在已读部分的首次与最近提及。",
                      "选好人名或物品后，询问上次出现的位置或相关事件。",
                      "选中一个人名，查看原文明确提到的交付、同行、帮助和自称。",
                    ][tab]
                  }
                </p>
                {!book.cursor && (
                  <button className="soft" onClick={() => mark(page.end)}>
                    <BookmarkCheck size={16} />
                    标记本页已读
                  </button>
                )}
              </>
            )}
          </div>
        ) : (
          <>
            <h3 className="term">{matches.term}</h3>
            {tab === 0 && (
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
                {!matches.previous && (
                  <p className="notice">此前未找到相同写法。</p>
                )}
                {other.map((q) =>
                  excerpt(
                    q,
                    q.start === anchor?.start ? "当前选区" : "其他提及",
                  ),
                )}
                {matches.before !== null && (
                  <button className="soft" onClick={more} disabled={loading}>
                    加载更早的原文
                  </button>
                )}
              </>
            )}
            {tab === 1 && (
              <>
                {analysis?.external && (
                  <p className="notice">
                    已启用外部模型。提问时，问题、选中的词和相关已读片段可能发送给模型服务商。
                  </p>
                )}
                <form
                  className="question"
                  onSubmit={(e) => {
                    e.preventDefault();
                    ask(query);
                  }}
                >
                  <input
                    aria-label="问前文"
                    value={query}
                    maxLength={200}
                    placeholder="想回忆哪段情节？"
                    onChange={(e) => {
                      setQuery(e.target.value);
                      setAnswer(undefined);
                    }}
                    disabled={busy}
                  />
                  <button
                    className="icon"
                    aria-label="提交问题"
                    disabled={!analysis || !query.trim() || busy}
                  >
                    {busy ? <LoaderCircle size={18} /> : <ArrowUp size={18} />}
                  </button>
                </form>
                {answer && (
                  <>
                    <ToolTrace answer={answer} />
                    {answer.items.length === 0 && (
                      <p className="notice">在已读内容中未找到足够依据。</p>
                    )}
                    {answer.items.map((q) => (
                      <button
                        className="excerpt"
                        onClick={() => preview(q)}
                        key={`${q.start}-${q.end}`}
                      >
                        <span className="meta">
                          <QuoteIcon size={13} />
                          {labels[q.kind]}
                          <ChevronRight size={14} />
                        </span>
                        {q.text}
                      </button>
                    ))}
                  </>
                )}
                <div className="suggest">
                  {suggestions.map((q) => (
                    <button
                      key={q}
                      disabled={!analysis || busy}
                      onClick={() => ask(q)}
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </>
            )}
            {tab === 2 && (
              <>
                {!relations.length && (
                  <p className="notice">
                    {pending
                      ? "正在分析相关片段…"
                      : "当前未找到有明确原文依据的关系。"}
                  </p>
                )}
                {relations.map((edge, i) => (
                  <button
                    className="edge"
                    key={i}
                    onClick={() => preview(edge)}
                  >
                    <b>{edge.subject}</b>
                    <span>
                      {labels[edge.predicate]}
                      <svg width="62" height="9" viewBox="0 0 62 9">
                        <path
                          d="M1 4H59l-4 -3m4 3 -4 3"
                          fill="none"
                          stroke="currentColor"
                        />
                      </svg>
                    </span>
                    <b>{edge.object}</b>
                    <ChevronRight size={15} />
                  </button>
                ))}
                {!!relations.length && (
                  <p className="notice">
                    点击关系查看原句，同名人物请结合上下文核对。
                  </p>
                )}
              </>
            )}
          </>
        )}
      </div>
      <div className="mode">
        <i />
        {!analysis
          ? "正在确认提问模式"
          : analysis.external
            ? "外部模型"
            : analysis.model
              ? "本机模型"
              : "本地规则模式"}
        <span>
          {pending
            ? "正在整理已读片段"
            : analysis?.failed
              ? "部分片段未处理"
              : analysis?.total
                ? "已读片段已整理"
                : "原文可用"}
        </span>
        {!!analysis?.failed && (
          <button
            onClick={() =>
              api(key + "/analysis/retry", "POST", { revision }).catch(fail)
            }
          >
            重试
          </button>
        )}
      </div>
    </aside>
  );
}
