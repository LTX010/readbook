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
export type ShelfBook = Book & { view_chapter: number };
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
export type ReadingScope = {
  book_id: string;
  revision: number;
  cursor: number;
};

export function matchesBook(scope: ReadingScope, book: Book, spans: Span[]) {
  return (
    scope.book_id === book.id &&
    scope.revision === book.revision &&
    scope.cursor === book.cursor &&
    spans.every(
      ({ start, end }) =>
        Number.isInteger(start) &&
        Number.isInteger(end) &&
        start >= 0 &&
        start < end &&
        end <= book.cursor,
    )
  );
}

export type Mentions = ReadingScope & {
  term: string;
  first: Quote;
  previous: Quote | null;
  hits: Quote[];
  before: number | null;
};
export type Answer = ReadingScope & {
  intent: string;
  status: "RAW_ONLY" | "EVIDENCE" | "INSUFFICIENT";
  engine: "rules" | "model";
  tools: string[];
  steps?: {
    tool: "search" | "person" | "relations" | "memory" | "first" | "previous";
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
export type Analysis = Pick<ReadingScope, "book_id" | "revision"> & {
  agent_version?: "legacy" | "v2";
  model: boolean;
  external: boolean;
  model_state: "disabled" | "connecting" | "ready" | "unavailable";
  done: number;
  total: number;
  failed: number;
};
export const title = (b: Book) => b.filename.replace(/\.txt$/i, "");
export const chars = (s: string) => Array.from(s);
export function progress(b: Book) {
  if (b.cursor === b.n_chars) return "100%";
  if (b.cursor === 0) return "0%";
  const hundredths = Math.floor((10000 * b.cursor) / b.n_chars);
  return hundredths ? hundredths / 100 + "%" : "<0.01%";
}
const messages: Record<string, string> = {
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
    public readonly code: string,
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
