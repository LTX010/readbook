import { useCallback, useEffect, useRef, useState } from "react";
import { Analysis, api, ApiError } from "./api";

const modes = {
  disabled: "本地规则模式",
  connecting: "正在连接本机模型",
  unavailable: "模型暂不可用",
  ready: "本机模型已就绪",
};

export function useAnalysis(
  key: string,
  revision: number,
  fail: (e: unknown) => void,
) {
  const [analysis, setAnalysis] = useState<Analysis>();
  const [retrying, setRetrying] = useState(false);
  const [offline, setOffline] = useState(false);
  const pending = useRef<AbortController | null>(null);

  const refresh = useCallback(
    async (retry = false) => {
      // A manual retry supersedes an older poll. Never let a poll cancel a write.
      if (pending.current && !retry) return;
      pending.current?.abort();
      const controller = new AbortController();
      pending.current = controller;
      // A hung local status request must not block all subsequent polls.
      const timeout = window.setTimeout(() => controller.abort(), 8000);
      if (retry) setRetrying(true);
      try {
        const data = await api<Analysis>(
          key + (retry ? "/analysis/retry" : "/analysis?revision=" + revision),
          retry ? "POST" : "GET",
          retry ? { revision } : undefined,
          { signal: controller.signal },
        );
        if (pending.current !== controller) return;
        if (key !== "/" + data.book_id || revision !== data.revision) return;
        setAnalysis(data);
        setOffline(false);
      } catch (e) {
        if (pending.current !== controller) return;
        if (retry || (e instanceof ApiError && [404, 409].includes(e.status)))
          fail(e);
        else setOffline(true);
      } finally {
        window.clearTimeout(timeout);
        if (pending.current === controller) {
          pending.current = null;
          if (retry) setRetrying(false);
        }
      }
    },
    [key, revision, fail],
  );

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 3500);
    return () => {
      clearInterval(timer);
      pending.current?.abort();
      pending.current = null;
    };
  }, [refresh]);

  const pendingWork =
    !!analysis && analysis.done + analysis.failed < analysis.total;
  const waiting =
    analysis?.model_state === "connecting" ||
    analysis?.model_state === "unavailable";
  return { analysis, offline, retrying, refresh, pendingWork, waiting };
}

export function AnalysisStatus({
  analysis,
  offline,
  retrying,
  refresh,
  pendingWork,
  waiting,
}: ReturnType<typeof useAnalysis>) {
  if (offline || !analysis) {
    return (
      <div className="mode" role="status">
        {offline ? "暂时无法获取分析状态，正在重试…" : "正在获取分析状态…"}
      </div>
    );
  }
  const { model_state: state, done, total, failed } = analysis;
  let progress = total ? "已读片段已整理" : "原文可用";
  if (failed) progress = "部分未完成";
  if (pendingWork) progress = waiting ? "后台分析已暂停" : "正在整理";
  return (
    <div className="mode" role="status" data-state={state}>
      <div className="modeRow">
        <strong>
          {analysis.external ? "外部模型" : modes[state]}
          {" · " + analysis.agent_version.toUpperCase()}
        </strong>
        <span>
          {progress}
          {total > 0 && ` · ${done}/${total}`}
        </span>
      </div>
      {waiting && (
        <p>
          当前使用本地规则检索。
          {pendingWork ? "连接成功后自动继续分析。" : "系统会自动检查连接。"}
        </p>
      )}
      {failed > 0 && (
        <div className="modeRow failed">
          {failed} 个片段分析失败
          <button disabled={retrying} onClick={() => void refresh(true)}>
            {retrying ? "正在提交…" : waiting ? "重新排队" : "重试"}
          </button>
        </div>
      )}
    </div>
  );
}

export function relationNotice({
  analysis,
  offline,
  pendingWork,
  waiting,
}: ReturnType<typeof useAnalysis>) {
  if (offline) return "暂时无法确认分析进度，关系可能不完整。";
  if (!analysis) return "正在获取分析状态…";
  if (pendingWork) {
    return waiting ? "后台分析已暂停，仍可查找已读原文。" : "正在分析相关片段…";
  }
  if (analysis.failed) return "部分片段分析失败，关系可能不完整。";
  return "当前未找到有明确原文依据的关系。";
}
