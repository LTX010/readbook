import { ChevronRight, Quote as QuoteIcon } from "lucide-react";
import type { Answer, Span } from "../api";
import { ToolTrace } from "./ToolTrace";

const labels: Record<string, string> = {
  QUOTE: "原文",
  GUESS: "猜测",
  SELF_REPORT: "自述",
  REPORTED: "转述",
};

export function AnswerView({
  answer,
  direct,
  preview,
}: {
  answer: Answer;
  direct: boolean;
  preview: (span: Span) => void;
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
      <ToolTrace answer={answer} direct={direct} />
    </>
  );
}
