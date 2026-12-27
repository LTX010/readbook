import { useLayoutEffect, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import {
  api,
  ApiError,
  Book,
  Candidate,
  Character,
  chars,
  matchesBook,
  Portrait,
  ProfileFact,
  ProfileSource,
  Span,
} from "../api";
import { ToolTrace } from "./ToolTrace";
import "./profile.css";

type Props = {
  book: Book;
  anchor: Span | null;
  name: string;
  visible: boolean;
  preview: (span: Span, signal?: AbortSignal) => void;
  fail: (error: unknown) => void;
};

function validCard(card: Character, book: Book, name: string) {
  const facts = [...card.identity, ...card.appearance, ...card.highlights];
  const sources = [
    ...card.choices.map((c) => c.source),
    ...facts.flatMap((f) => (f.via ? [f.source, f.via] : [f.source])),
  ];
  return (
    card.name === name &&
    matchesBook(card, book, sources) &&
    facts.every(
      (f) => f.max_input_end === undefined || f.max_input_end <= book.cursor,
    ) &&
    (!card.image || card.image.startsWith("data:image/png;base64,"))
  );
}

export function CharacterProfile({
  book,
  anchor,
  name,
  visible,
  preview,
  fail,
}: Props) {
  const [input, setInput] = useState(name);
  const [choices, setChoices] = useState<Candidate[]>([]);
  const [candidate, setCandidate] = useState<number>();
  const [selection, setSelection] = useState(anchor);
  const [card, setCard] = useState<Character>();
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState<"profile" | "portrait">("profile");
  const [message, setMessage] = useState("");
  const [expired, setExpired] = useState(false);
  const [edited, setEdited] = useState(false);
  const sequence = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const path = "/" + book.id;
  const revision = book.revision;

  function cancel() {
    sequence.current++;
    controller.current?.abort();
  }
  function begin(kind: "profile" | "portrait") {
    cancel();
    controller.current = new AbortController();
    setAction(kind);
    setBusy(true);
    setMessage("");
    return { id: sequence.current, signal: controller.current.signal };
  }
  function problem(e: unknown) {
    if (e instanceof ApiError && [404, 409].includes(e.status)) {
      setCard(undefined);
      setChoices([]);
      fail(e);
      return;
    }
    if (
      e instanceof ApiError &&
      ["PROFILE_EXPIRED", "PORTRAIT_CONFIG_CHANGED"].includes(e.code)
    )
      setExpired(true);
    setMessage(
      e instanceof ApiError ? e.message : "本地服务连接失败，请稍后重试",
    );
  }
  function edit(value: string) {
    cancel();
    setEdited(true);
    setInput(value);
    setBusy(false);
    setMessage("");
    setCandidate(undefined);
    setChoices([]);
    setSelection(null);
    setCard(undefined);
  }

  async function load(
    term: string,
    span: Span | null,
    choice?: number,
    external = false,
  ) {
    const { id, signal } = begin("profile");
    setCandidate(choice);
    setExpired(false);
    if (!external) setCard(undefined);
    if (choice === undefined) setChoices([]);
    try {
      if (!span) {
        const found = await api<{ selection: Span | null }>(
          path + "/find",
          "POST",
          { term, revision },
          { signal },
        );
        if (id !== sequence.current) return;
        span = found.selection;
        if (!span) {
          setMessage("已读范围内暂无相关记录。");
          return;
        }
      }
      setSelection(span);
      const result = await api<Character>(
        path + "/profile",
        "POST",
        {
          revision,
          selection: span,
          candidate: choice,
          use_external: external,
        },
        { signal },
      );
      if (
        id !== sequence.current ||
        !validCard(result, book, term) ||
        result.candidate !== (choice ?? null) ||
        result.selection.start !== span.start ||
        result.selection.end !== span.end
      )
        return;
      if (result.choices.length) setChoices(result.choices);
      else setCard(result);
    } catch (e) {
      if (id === sequence.current) problem(e);
    } finally {
      if (id === sequence.current) setBusy(false);
    }
  }

  useLayoutEffect(() => {
    if (!edited) setInput(name);
    // A reopened drawer obtains a fresh scope and can reuse a cached illustration.
    // It never resubmits the external text or image authorizations.
    if (visible && (edited ? selection : name)) {
      void load(
        edited ? input.trim() : name,
        edited ? selection : anchor,
        candidate,
      );
    }
    return cancel;
  }, [visible, name]);

  async function draw(card: Character) {
    const { id, signal } = begin("portrait");
    try {
      const result = await api<Portrait>(
        path + "/profile/portrait",
        "POST",
        {
          revision,
          selection,
          candidate,
          service: "local",
          profile_ref: card.profile_ref,
        },
        { signal },
      );
      if (
        id === sequence.current &&
        result.profile_ref === card.profile_ref &&
        matchesBook(result, book, []) &&
        result.image.startsWith("data:image/png;base64,")
      )
        setCard({ ...card, image: result.image });
    } catch (e) {
      if (id === sequence.current) problem(e);
    } finally {
      if (id === sequence.current) setBusy(false);
    }
  }
  function source(s: ProfileSource) {
    return preview(s, controller.current?.signal);
  }
  function fact(item: ProfileFact) {
    const q = item.source;
    return (
      <div key={item.kind + q.start + (item.value ?? "")}>
        <button className="excerpt" onClick={() => source(q)}>
          <span className="meta">
            {item.kind} · 第 {q.chapter} 章 · 第 {q.paragraph} 段
          </span>
          {item.value || q.text}
        </button>
        {item.via && (
          <button className="via" onClick={() => source(item.via!)}>
            身份关联 · {item.via.text}
          </button>
        )}
      </div>
    );
  }
  const term = input.trim();
  const valid = term && chars(term).length <= 24 && !/\s/.test(term);
  return (
    <>
      <form
        className="find"
        onSubmit={(e) => {
          e.preventDefault();
          if (valid) {
            setEdited(true);
            void load(term, null);
          }
        }}
      >
        <Search size={18} />
        <input
          aria-label="查找人物形象"
          placeholder="输入已读人物姓名…"
          value={input}
          onChange={(e) => edit(e.target.value)}
        />
        {input && (
          <button type="button" aria-label="清空人物" onClick={() => edit("")}>
            <X size={16} />
          </button>
        )}
        <button className="findGo" disabled={!valid}>
          查找
        </button>
      </form>
      <div className="results character" aria-live="polite">
        {visible && (
          <>
            {!!choices.length && (
              <div aria-label="同名人物" role="group">
                <h3>请选择人物</h3>
                {choices.map(({ value, source: q }) => (
                  <button
                    key={q.start}
                    className="excerpt choice"
                    aria-pressed={candidate === q.start}
                    onClick={() => void load(term, selection, q.start)}
                  >
                    <span className="meta">
                      {value} · 第 {q.chapter} 章 · 第 {q.paragraph} 段
                    </span>
                    {candidate === undefined && q.text}
                  </button>
                ))}
              </div>
            )}
            {action === "profile" && (busy || message) && (
              <p className="notice" role="status">
                {busy ? "正在核对已读原文…" : message}
              </p>
            )}
            {!choices.length && !card && !busy && !message && (
              <p className="notice">
                划选或输入姓名，查看已读原文中的身份、外貌与言行。
              </p>
            )}
            {card && (
              <article>
                <h3 className="term">{card.name}</h3>
                {card.fallback && (
                  <p className="notice fallback">
                    {card.fallback === "timeout"
                      ? "模型响应超时"
                      : card.fallback === "unavailable"
                        ? "模型暂不可用"
                        : "模型选证未通过校验"}
                    ，已改用本地规则。
                  </p>
                )}
                <h4>基本身份</h4>
                {card.identity.map(fact)}
                <h4>AI 人物立绘</h4>
                {!card.appearance.length ? (
                  <p className="notice">暂无可核实的外貌依据，无法生成立绘。</p>
                ) : (
                  <>
                    {card.image ? (
                      <figure>
                        <img
                          src={card.image}
                          alt={card.name + "的 AI 示意图"}
                        />
                        <figcaption>AI 示意图 · 仅供参考</figcaption>
                      </figure>
                    ) : card.service === "local" ? (
                      <>
                        <p className="notice">
                          仅将已核实的外貌特征交给本机图像服务，不发送姓名和原文。
                        </p>
                        {action === "portrait" && message && (
                          <p className="notice fallback" role="status">
                            {message}
                          </p>
                        )}
                        <button
                          className="soft"
                          disabled={busy || expired}
                          onClick={() => void draw(card)}
                        >
                          {action === "portrait" && busy ? (
                            <span role="status">正在生成立绘…</span>
                          ) : (
                            "生成立绘"
                          )}
                        </button>
                      </>
                    ) : (
                      <p className="notice">
                        本机立绘服务未启用，可查看原文依据。
                      </p>
                    )}
                    <details>
                      <summary>立绘依据 · {card.appearance.length} 条</summary>
                      {card.appearance.map(fact)}
                    </details>
                  </>
                )}
                <h4>代表性言行</h4>
                {card.highlights.length ? (
                  card.highlights.map(fact)
                ) : (
                  <p className="notice">暂无可核实的言行。</p>
                )}
                <ToolTrace answer={card} direct={false} />
                {card.external && card.engine !== "model" && (
                  <>
                    <p className="notice">
                      点击整理会向外部文字模型发送姓名及相关已读原句。
                    </p>
                    <button
                      className="soft"
                      disabled={busy}
                      onClick={() =>
                        void load(term, selection, candidate, true)
                      }
                    >
                      使用外部模型整理
                    </button>
                  </>
                )}
              </article>
            )}
          </>
        )}
      </div>
    </>
  );
}
