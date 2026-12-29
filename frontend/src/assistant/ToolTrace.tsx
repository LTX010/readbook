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
  person: "查询人物",
  memory: "查询长期记忆",
  understand: "理解问题与拆解任务",
  plan: "选择工具",
  analyze: "分析证据",
  reflect: "复核证据",
  replan: "选择补查方式",
  revise_plan: "修正问题理解与目标",
  reselect: "重新选证",
  fallback: "转为本地检索",
};

function traceMode({ engine, tools }: Pick<Answer, "engine" | "tools">) {
  if (engine !== "model") return "本地规则检索";
  if (tools.includes("revise_plan")) return "模型修正计划与复核";
  if (tools.includes("reselect")) return "模型复核与重选";
  if (tools.includes("replan")) return "模型复核与补查";
  return tools.includes("reflect") ? "模型规划与复核" : "模型规划";
}

export function ToolTrace({
  answer,
  direct,
}: {
  answer: Pick<Answer, "steps" | "tools" | "engine">;
  direct: boolean;
}) {
  const steps = answer.steps;
  const mode = traceMode(answer);
  return (
    <details className="notice toolTrace">
      <summary>
        {mode} · {steps.length} 次查找
      </summary>
      {steps.length > 0 && answer.tools.includes("understand") && (
        <p>
          {answer.tools
            .filter((tool) =>
              [
                "understand",
                "plan",
                "analyze",
                "reflect",
                "replan",
                "revise_plan",
                "reselect",
                "select",
                "fallback",
                "verify",
              ].includes(tool),
            )
            .map((tool) => operations[tool])
            .join(" → ")}
        </p>
      )}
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
