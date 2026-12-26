import { useLayoutEffect, useRef, useState } from "react";
import { ChevronRight, ImagePlus, UserRound, Quote } from "lucide-react";
import { api, ApiError, type Character, type Citation, type Span } from "./api";

type Props = {
  bookId: string;
  revision: number;
  selection: Span | string;
  preview: (span: Span) => void;
  fail: (e: unknown) => void;
};

const facets = {
  identity: "基本身份",
  appearance: "立绘依据",
  highlights: "代表性言行",
  alias: "沿已确认的别名补查",
};

function ProfileTrace({ card }: { card: Character }) {
  const mode =
    card.engine === "rules"
      ? "本地规则"
      : card.external
        ? "外部模型"
        : "本机模型";
  return (
    <>
      {card.fallback && (
        <p className="notice fallback" role="status">
          {card.fallback === "timeout"
            ? "模型响应超时"
            : card.fallback === "unavailable"
              ? "模型暂不可用"
              : "模型选证未通过校验"}
          ，已改用本地规则。
        </p>
      )}
      <details className="toolTrace notice">
        <summary>
          {mode} · {card.steps.length} 次查找
        </summary>
        <ol>
          {card.steps.map((step) => (
            <li key={step.facet}>
              {facets[step.facet]} · {step.ids.length} 条候选原文
            </li>
          ))}
        </ol>
      </details>
    </>
  );
}

function Location({ source }: { source: Citation }) {
  return (
    <span className="characterLocation">
      第 {source.chapter} 章 · 第 {source.paragraph} 段{" "}
      <ChevronRight size={14} />
    </span>
  );
}

export function CharacterProfile({
  bookId,
  revision,
  selection,
  preview,
  fail,
}: Props) {
  const [candidate, setCandidate] = useState<number>();
  const [card, setCard] = useState<Character | null>();
  const resolved = useRef<Span | null>(null);
  const [pending, setPending] = useState<"review" | "image" | null>(null);
  const [error, setError] = useState("");
  const [imageError, setImageError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const active = useRef<AbortController | null>(null);
  const path = "/" + bookId + "/profile";

  useLayoutEffect(() => {
    const controller = new AbortController();
    active.current = controller;
    setCard(undefined);
    setPending(null);
    setError("");
    setImageError("");
    const { signal } = controller;
    async function load() {
      try {
        const hit =
          typeof selection === "string"
            ? (
                await api<{ selection: Span | null }>(
                  "/" + bookId + "/find",
                  "POST",
                  { revision, term: selection },
                  { signal },
                )
              ).selection
            : selection;
        if (signal.aborted) return;
        resolved.current = hit;
        if (!hit) {
          setCard(null);
          return;
        }
        const result = await api<Character>(
          path,
          "POST",
          { revision, selection: hit, candidate },
          { signal },
        );
        if (!signal.aborted) setCard(result);
      } catch (e) {
        if (signal.aborted) return;
        if (e instanceof ApiError && [404, 409].includes(e.status)) fail(e);
        else setError("暂时无法读取人物形象。");
      }
    }
    void load();
    return () => controller.abort();
  }, [bookId, path, revision, selection, candidate, attempt, fail]);

  async function submit(action: "review" | "image") {
    const signal = active.current?.signal;
    if (!signal || signal.aborted || !card || pending) return;
    setPending(action);
    setError("");
    setImageError("");
    try {
      const data = await api<Character>(
        action === "image" ? path + "/portrait" : path,
        "POST",
        {
          revision,
          selection: resolved.current,
          candidate,
          ...(action === "image"
            ? { service: card.service, profile_ref: card.profile_ref }
            : { use_external: true }),
        },
        { signal },
      );
      if (!signal.aborted) setCard(data);
    } catch (e) {
      if (signal.aborted) return;
      if (e instanceof ApiError && [404, 409].includes(e.status)) fail(e);
      else {
        const report = action === "image" ? setImageError : setError;
        report(e instanceof ApiError ? e.message : "请求失败，请稍后重试。");
      }
    } finally {
      if (!signal.aborted) setPending(null);
    }
  }

  if (card === null) return <p className="notice">已读部分暂无相关记录。</p>;
  if (!card)
    return (
      <div className="notice" role="status">
        {error ? (
          <>
            {error}{" "}
            <button className="soft" onClick={() => setAttempt(attempt + 1)}>
              重试
            </button>
          </>
        ) : (
          "正在整理已读原文…"
        )}
      </div>
    );

  function quote(source: Citation, label: string) {
    return (
      <button
        key={source.start}
        className="excerpt"
        onClick={() => preview(source)}
      >
        <span className="meta">
          {label} <Location source={source} />
        </span>
        {source.text}
      </button>
    );
  }

  if (card.choices.length > 0 && candidate === undefined) {
    return (
      <section className="character">
        <h3>请选择「{card.name}」的身份</h3>
        <p className="notice">已读原文中有不同身份的记录，选择一条查看。</p>
        {card.choices.map(({ value, source }) => (
          <div className="characterChoice" key={source.start}>
            <button onClick={() => setCandidate(source.start)}>
              <strong>{value}</strong>
              {source.text}
            </button>
            <button onClick={() => preview(source)}>
              <Location source={source} />
            </button>
          </div>
        ))}
      </section>
    );
  }

  const visualSources = new Map<number, Citation>();
  for (const { source, via } of card.appearance) {
    visualSources.set(source.start, source);
    if (via) visualSources.set(via.start, via);
  }
  return (
    <div className="character" aria-label="人物形象" role="region">
      {card.external &&
        card.engine === "rules" &&
        card.steps.some((step) => step.ids.length > 0) && (
          <div className="profileReview">
            <p className="notice">
              使用外部文字模型时，会发送人名和相关已读候选原文。
            </p>
            <button
              className="soft"
              disabled={!!pending}
              onClick={() => submit("review")}
            >
              {pending === "review" ? "正在核对证据…" : "用外部模型整理"}
            </button>
          </div>
        )}
      {error && (
        <p className="notice fallback" role="status">
          {error}
        </p>
      )}
      <section>
        <h3>
          <UserRound size={16} />
          基本身份
          {candidate !== undefined && (
            <button
              className="switchCharacter"
              onClick={() => setCandidate(undefined)}
            >
              切换身份
            </button>
          )}
        </h3>
        {card.identity.map(({ kind, value, source }) => (
          <button
            className="characterFact"
            key={kind + value}
            onClick={() => preview(source)}
          >
            <span>{kind}</span>
            <strong>{value}</strong>
            <Location source={source} />
          </button>
        ))}
      </section>
      <section className="portrait">
        <h3>
          <ImagePlus size={16} />
          AI 人物立绘
        </h3>
        {!card.appearance.length ? (
          <p className="notice">已读内容中暂无足够的外貌描写。</p>
        ) : (
          <>
            {card.image && (
              <figure>
                <img src={card.image} alt={card.name + "的 AI 人物立绘"} />
                <figcaption>AI 示意图</figcaption>
              </figure>
            )}
            <details>
              <summary>立绘依据 · {visualSources.size} 处原文</summary>
              {[...visualSources.values()]
                .sort((a, b) => a.start - b.start)
                .map((source) => quote(source, "原文"))}
            </details>
            {!card.image && (
              <>
                {card.service === "disabled" ? (
                  <p className="notice">未配置图像服务，仍可查看立绘依据。</p>
                ) : (
                  <>
                    <p className="notice">
                      {card.service === "external"
                        ? "将以下特征发送给外部图像服务"
                        : "本机图像服务将使用以下特征"}
                    </p>
                    <p className="visualTraits">
                      {card.appearance.map((item) => item.value).join("、")}
                    </p>
                    <button
                      className="soft"
                      disabled={!!pending}
                      onClick={() => submit("image")}
                    >
                      {pending === "image"
                        ? "正在生成立绘…"
                        : imageError
                          ? "重新生成"
                          : "生成立绘"}
                    </button>
                    {imageError && (
                      <p className="notice" role="status">
                        {imageError}
                      </p>
                    )}
                  </>
                )}
              </>
            )}
          </>
        )}
      </section>
      <section>
        <h3>
          <Quote size={16} />
          代表性言行
        </h3>
        {card.highlights.length ? (
          card.highlights.map(({ kind, source }) => quote(source, kind))
        ) : (
          <p className="notice">暂未找到能明确归于此人的言行。</p>
        )}
      </section>
      <ProfileTrace card={card} />
    </div>
  );
}
