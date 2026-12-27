import type { Answer } from "../api";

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

export function ToolTrace({
  answer,
  direct,
}: {
  answer: Answer;
  direct: boolean;
}) {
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
