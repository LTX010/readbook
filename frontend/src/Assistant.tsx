import { useState, useEffect, useRef } from "react";
import {
  ArrowUp,
  ChevronRight,
  Search,
  Network,
  UserRound,
  Quote as QuoteIcon,
  Sparkles,
  BookOpen,
  X,
  BookmarkCheck,
  ShieldCheck,
  MessageCircleQuestion,
  LoaderCircle,
} from "lucide-react";
import { api, Answer, Mentions, Quote, Span, Relation, Page } from "./api";
import { AnalysisStatus, relationNotice, useAnalysis } from "./AnalysisStatus";
import { CharacterProfile } from "./CharacterProfile";
import { BookDrawing } from "./Illustrations";

type Props = {
  page: Page;
  anchor: Span | null;
  setAnchor: (s: Span | null) => void;
  rollback: (end: number) => void;
  gap: boolean;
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
const intents = ["原文", "问前文", "关系", "形象"];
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

function ToolTrace({ answer, direct }: { answer: Answer; direct: boolean }) {
  const steps = answer.steps ?? [];
  let mode = "本地规则检索";
  if (answer.engine === "model") {
    mode = answer.tools.includes("plan")
      ? answer.tools.includes("select")
        ? "模型规划与选证"
        : "模型规划"
      : "模型选证";
  }
  return (
    <details className="notice toolTrace">
      <summary>
        {mode} · {steps.length} 次查找
      </summary>
      {steps.length > 0 ? (
        <ol>
          {steps.map((step, index) => {
            const origin = steps.findIndex((s) => s.ids.includes(step.source));
            return (
              <li key={index}>
                {origin >= 0
                  ? `沿第 ${origin + 1} 步线索`
                  : direct
                    ? "从问题"
                    : "从选区"}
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

function AnswerView({
  answer,
  direct,
  preview,
}: {
  answer: Answer;
  direct: boolean;
  preview: Props["preview"];
}) {
  return (
    <>
      {answer.fallback && (
        <p className="notice fallback" role="status">
          {answer.fallback === "timeout"
            ? "模型响应超时"
            : answer.fallback === "unavailable"
              ? "模型暂不可用"
              : "模型结果未通过校验"}
          ，本次已改用本地规则检索。
        </p>
      )}
      <ToolTrace answer={answer} direct={direct} />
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
            {labels[q.kind]} · 第 {q.line} 行
            <ChevronRight size={14} />
          </span>
          {q.text}
        </button>
      ))}
    </>
  );
}

// A question mark also lets readers explicitly ask about an ambiguous short phrase.
function isQuestion(value: string) {
  return (
    Array.from(value).length > 24 ||
    /[?？\s]|谁|什么|怎么|怎样|如何|为什么|为何|哪[里儿个位次天年种件]|在哪|多久|多少|是否|有没有|能不能|几[次个点年天时]|[吗呢]$|请问|我忘了|想不起/.test(
      value,
    )
  );
}

export function Assistant({
  page,
  anchor,
  setAnchor,
  rollback,
  gap,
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
  const [lookupAnswer, setLookupAnswer] = useState<Answer>();
  const [askingLookup, setAskingLookup] = useState(false);
  const term = input.trim();
  const questionMode = isQuestion(term);
  const [missing, setMissing] = useState(false);
  const [matches, setMatches] = useState<Mentions>();
  const [relations, setRelations] = useState<Relation[]>([]);
  const [answer, setAnswer] = useState<Answer>();
  const status = useAnalysis(key, revision, fail);
  const canAsk = !!status.analysis && !status.offline && !!book.cursor;
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);
  const search = useRef(0);
  useEffect(
    () => () => {
      search.current++;
      request.current++;
    },
    [],
  );
  const selected = anchor && anchor.end <= book.cursor ? anchor : null;
  // A selection beyond the cursor can be a local lookup term, never evidence.
  const profileSelection =
    selected && matches?.term === term
      ? selected
      : tab === 3 &&
          !term &&
          !selected &&
          anchor &&
          book.cursor > 0 &&
          anchor.start >= page.start &&
          anchor.end <= page.end
        ? Array.from(page.text)
            .slice(anchor.start - page.start, anchor.end - page.start)
            .join("")
        : null;
  const call = <T,>(name: string, body: object = {}) =>
    api<T>(key + "/" + name, "POST", {
      revision,
      selection: selected,
      ...body,
    });
  useEffect(() => {
    const id = ++request.current;
    const searchId = ++search.current;
    setLookupAnswer(undefined);
    setAskingLookup(false);
    setAnswer(undefined);
    setBusy(false);
    setMatches(undefined);
    setRelations([]);
    setInput("");
    setQuery("");
    if (anchor) setTab((current) => (current === 3 ? 3 : 0));
    setMissing(false);
    setLoading(false);
    if (!selected) return;
    setLoading(true);
    call<Mentions>("mentions")
      .then((data) => {
        if (request.current === id) {
          setMatches(data);
          if (search.current === searchId) setInput(data.term);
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
  }, [tab, selected, status.analysis?.done]);

  function editLookup(value: string) {
    search.current++;
    setInput(value);
    setMissing(false);
    setLookupAnswer(undefined);
    setAskingLookup(false);
  }

  async function lookup(asQuestion: boolean) {
    if (!term || askingLookup || (asQuestion && !canAsk)) return;
    const id = ++search.current;
    setMissing(false);
    try {
      if (asQuestion) {
        setAskingLookup(true);
        setLookupAnswer(undefined);
        // The shared lookup field replaces a previous name, even if its card is open.
        const result = await call<Answer>("ask", {
          question: term,
          selection: null,
        });
        if (search.current !== id) return;
        setLookupAnswer(result);
        if (result.fallback) void status.refresh();
        return;
      }
      const data = await api<{ selection: Span | null }>(
        key + "/find",
        "POST",
        { term, revision },
      );
      if (search.current !== id) return;
      if (data.selection) setAnchor(data.selection);
      else setMissing(true);
    } catch (e) {
      if (search.current === id) fail(e);
    } finally {
      if (search.current === id) setAskingLookup(false);
    }
  }

  async function ask(question: string) {
    if (!canAsk || !question.trim() || busy) return;
    const id = request.current;
    setBusy(true);
    setQuery(question);
    setAnswer(undefined);
    try {
      const result = await call<Answer>("ask", { question });
      if (request.current === id) {
        setAnswer(result);
        if (result.fallback) void status.refresh();
      }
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
            : "暂无已读记录"}
        </span>
        {selected && selected.end < book.cursor && (
          <button onClick={() => rollback(selected.end)}>回退到选区</button>
        )}
        {book.cursor > 0 && <button onClick={() => rollback(0)}>重置</button>}
      </div>
      <div className="tabs">
        {[BookOpen, MessageCircleQuestion, Network, UserRound].map(
          (Icon, i) => (
            <button key={i} aria-pressed={tab === i} onClick={() => setTab(i)}>
              <Icon size={16} />
              {intents[i]}
            </button>
          ),
        )}
      </div>
      {status.analysis?.external && (
        <p className="notice">
          已启用外部模型。提问时，问题、选中的词和相关已读片段可能发送给模型服务商。
        </p>
      )}
      {tab === 1 ? (
        <>
          {selected && matches && (
            <div className="questionContext">
              <h3 className="term">{matches.term}</h3>
              <button
                onClick={() => setAnchor(null)}
                aria-label="取消选区，直接提问"
              >
                <X size={16} />
              </button>
            </div>
          )}
          <form
            className="question"
            onSubmit={(e) => {
              e.preventDefault();
              e.currentTarget.querySelector("input")?.focus();
              ask(query);
            }}
          >
            <input
              aria-label="问前文"
              value={query}
              maxLength={200}
              placeholder={
                selected ? "围绕选中文字提问…" : "直接提问，想回忆哪段情节？"
              }
              onChange={(e) => {
                setQuery(e.target.value);
                setAnswer(undefined);
              }}
              disabled={!book.cursor}
              readOnly={busy}
            />
            <button
              className="icon"
              aria-label="提交问题"
              disabled={!canAsk || !query.trim() || busy}
            >
              {busy ? <LoaderCircle size={18} /> : <ArrowUp size={18} />}
            </button>
          </form>
        </>
      ) : (
        <>
          <form
            className="find"
            onSubmit={(e) => {
              e.preventDefault();
              e.currentTarget.querySelector("input")?.focus();
              void lookup(questionMode);
            }}
          >
            <Search size={18} />
            <input
              value={input}
              placeholder={
                tab === 3 ? "输入人名查看形象…" : "查人名、线索或直接提问…"
              }
              aria-label="查找已读原文"
              maxLength={200}
              onChange={(e) => editLookup(e.target.value)}
            />
            {input && (
              <button
                aria-label="清空查找"
                type="button"
                onClick={() => {
                  editLookup("");
                  setAnchor(null);
                }}
              >
                <X size={16} />
              </button>
            )}
            <button
              className="findGo"
              disabled={!term || askingLookup || (questionMode && !canAsk)}
            >
              {askingLookup ? "检索中" : questionMode ? "提问" : "查找"}
            </button>
          </form>
          {missing && (
            <div className="notice">
              {book.cursor ? (
                <>
                  已读部分未找到这个写法。
                  <button
                    className="askInstead"
                    disabled={!canAsk}
                    onClick={() => lookup(true)}
                  >
                    按问题检索
                  </button>
                </>
              ) : (
                "读到章末后会自动记录。"
              )}
            </div>
          )}
        </>
      )}
      <div className="results" aria-live="polite">
        {tab === 1 ? (
          <>
            {!selected && !answer && !busy && (
              <div className="onboard">
                <BookDrawing />
                <h3>{book.cursor ? "想回忆哪段情节？" : "暂无已读内容"}</h3>
                <p>
                  {book.cursor
                    ? "写下还记得的人物、地点或物件，例如“萧炎的测验结果是什么？”"
                    : "读完第一章后，就可以直接提问。"}
                </p>
              </div>
            )}
            {answer && (
              <AnswerView
                answer={answer}
                direct={!selected}
                preview={preview}
              />
            )}
            {selected && (
              <div className="suggest">
                {suggestions.map((q) => (
                  <button
                    key={q}
                    disabled={!canAsk || busy}
                    onClick={() => ask(q)}
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}
          </>
        ) : askingLookup ? (
          <p className="notice">正在查找已读原文…</p>
        ) : lookupAnswer ? (
          <AnswerView answer={lookupAnswer} direct preview={preview} />
        ) : tab === 3 && profileSelection && anchor && !missing ? (
          <CharacterProfile
            key={[book.id, revision, anchor.start, anchor.end].join(":")}
            bookId={book.id}
            revision={revision}
            selection={profileSelection}
            preview={preview}
            fail={fail}
          />
        ) : !matches || tab === 3 ? (
          <div className="onboard">
            <BookDrawing />
            {loading ? (
              <h3>正在查找…</h3>
            ) : anchor && !selected ? (
              <>
                <h3>选区超出已读范围</h3>
                <p>
                  {gap
                    ? "请先读完前面跳过的章节。"
                    : "读到章末后自动记录，届时即可查询。"}
                </p>
              </>
            ) : (
              <>
                <h3>
                  {tab === 3
                    ? "人物形象"
                    : tab === 0
                      ? "划选文字，回看前情"
                      : "查看人物关系"}
                </h3>
                <p>
                  {tab === 3
                    ? "划选或查找已读人名，查看基本身份、AI 人物立绘和代表性言行。"
                    : tab === 0
                      ? "输入人名查找首次和最近提及，或直接问“萧炎的测验结果是什么？”"
                      : "选中人名查看人物关系，或直接输入问题回查原文。"}
                </p>
                {!book.cursor && <p>在前台阅读并到达章末后自动记录。</p>}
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
            {tab === 2 && (
              <>
                {!relations.length && (
                  <p className="notice">{relationNotice(status)}</p>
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
      <AnalysisStatus {...status} />
    </aside>
  );
}
