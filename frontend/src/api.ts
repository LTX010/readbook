export type Book = {
  id: string;
  filename: string;
  n_chars: number;
  chapter_count: number;
  cursor: number;
  revision: number;
  view_offset: number;
  touched: number;
};
export type Position = { chapter: number; paragraph: number };
export type Span = { start: number; end: number };
export type Page = Span &
  Position & {
    book: Book;
    text: string;
    read_position: Position | null;
    chapter_start: number;
    chapter_end: number;
    unread_chapter: number | null;
    read_seconds: number;
  };
export type Quote = Span & {
  text: string;
  left: string;
  right: string;
  line: number;
};
export type Citation = Span & Position & { text: string };
type CharacterFact = {
  kind: string;
  value: string;
  source: Citation;
  via?: Citation;
};
export type ProfileStep = {
  tool: "search";
  facet: "identity" | "appearance" | "highlights" | "alias";
  source: string;
  ids: string[];
};
export type Character = {
  engine: "model" | "rules";
  external: boolean;
  steps: ProfileStep[];
  fallback: string | null;
  profile_ref?: string;
  name: string;
  choices: { value: string; source: Citation }[];
  identity: CharacterFact[];
  appearance: CharacterFact[];
  highlights: { kind: string; source: Citation }[];
  service: "external" | "local" | "disabled";
  image: string | null;
};
export type Mentions = {
  term: string;
  first: Quote;
  previous: Quote | null;
  hits: Quote[];
  before: number | null;
};
export type Answer = {
  engine: "rules" | "model";
  tools: string[];
  steps: {
    tool: "search" | "relations" | "first" | "previous";
    source: string;
    ids: string[];
  }[];
  fallback: string | null;
  items: (Span & { text: string; kind: string; line: number })[];
};
export type Relation = Span & {
  subject: string;
  predicate: string;
  object: string;
};
export type Analysis = {
  model: boolean;
  external: boolean;
  model_state: "disabled" | "connecting" | "ready" | "unavailable";
  done: number;
  total: number;
  failed: number;
};
export const title = (b: Book) => b.filename.replace(/\.txt$/i, "");
export const chars = (s: string) => Array.from(s);
export const progress = (b: Book) => Math.floor((100 * b.cursor) / b.n_chars);
const messages: Record<string, string> = {
  PROFILE_EXPIRED: "人物形象已更新，请重新打开卡片后再生成。",
  PORTRAIT_DISABLED: "未配置图像服务。",
  PORTRAIT_CONFIG_CHANGED: "图像服务配置已变更，请重新打开人物形象。",
  PORTRAIT_FAILED: "立绘生成失败，请检查图像服务后重试。",
  NO_APPEARANCE: "已读内容中暂无足够的外貌描写。",
  INVALID_TEXT: "请选择非空的 UTF-8 编码 TXT 文件",
  INVALID_RANGE: "请检查文字选区和已读范围",
  SCOPE_CHANGED: "阅读进度已变更，已刷新当前页面",
  BOOK_NOT_FOUND: "书籍已移除",
  FILE_TOO_LARGE: "文件不能超过 50 MiB",
  STORAGE_UNAVAILABLE: "本地存储暂不可用",
};
export class ApiError extends Error {
  constructor(
    public status: number,
    code: string,
  ) {
    super(messages[code] || "操作未完成，请重新尝试");
  }
}
export async function api<T>(
  path: string,
  method = "GET",
  data?: unknown,
  options?: Pick<RequestInit, "keepalive" | "signal">,
): Promise<T> {
  const form = data instanceof FormData;
  const response = await fetch("/api/books" + path, {
    ...options,
    method,
    headers: form || !data ? {} : { "Content-Type": "application/json" },
    body: form ? data : JSON.stringify(data),
  });
  if (!response.ok) {
    const reason = await response.json().catch(() => ({}));
    throw new ApiError(response.status, reason.code);
  }
  return response.status === 204 ? (undefined as T) : response.json();
}
