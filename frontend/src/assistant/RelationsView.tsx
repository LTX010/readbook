import { ChevronRight } from "lucide-react";
import type { Relation, Span } from "../api";

const labels: Record<string, string> = {
  GIVE: "交付",
  HELP: "帮助",
  WITH: "同行",
  SELF_ID: "自称",
};

type Props = {
  relations: Relation[];
  preview: (span: Span) => void;
  notice: string;
};

export function RelationsView({ relations, preview, notice }: Props) {
  return (
    <>
      {!relations.length && <p className="notice">{notice}</p>}
      {relations.map((edge, i) => (
        <button className="edge" key={i} onClick={() => preview(edge)}>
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
        <p className="notice">点击关系查看原句，同名人物请结合上下文核对。</p>
      )}
    </>
  );
}
