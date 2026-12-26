export type ExamFormat = "short" | "medium" | "long";

export interface Book {
  id: number;
  title: string;
  subject: string;
  total_pages: number;
  chunk_count: number;
  has_pdf?: boolean;
  can_render_image?: boolean;
  pdf_url?: string | null;
}

export interface PageChunk {
  id: number;
  chunk_index: number;
  content: string;
  overlap_with_prev: number;
}

export interface BookPageResponse {
  book_id: number;
  book_title: string;
  subject: string;
  pdf_page: number;
  printed_page: string;
  chapter: string;
  total_pages: number;
  prev_page: number | null;
  next_page: number | null;
  prev_text_page: number | null;
  next_text_page: number | null;
  has_pdf: boolean;
  can_render_image: boolean;
  pdf_url: string | null;
  is_empty_text: boolean;
  chunks: PageChunk[];
}

export interface SourceCitation {
  id: number;
  book_id: number;
  book_title: string;
  subject: string;
  pdf_page: number;
  printed_page: string;
  chapter: string;
  snippet: string;
  score: number;
}

export interface AskResponse {
  answer: string;
  sources: SourceCitation[];
}

export interface HealthResponse {
  status: string;
  db: string;
  ai_configured: boolean;
}

const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

async function fetchWithTimeout(
  url: string,
  options: RequestInit = {},
  timeoutMs = 75000
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export async function checkHealth(): Promise<HealthResponse> {
  const res = await fetchWithTimeout(`${API_BASE}/health`, {
    method: "GET",
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Health check failed (${res.status})`);
  }
  return res.json();
}

export async function fetchBooks(): Promise<Book[]> {
  const res = await fetchWithTimeout(`${API_BASE}/api/books`, {
    method: "GET",
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Failed to fetch books (${res.status})`);
  }
  return res.json();
}

export async function askQuestion(payload: {
  question: string;
  exam_format: ExamFormat;
  book_id: number | null;
}): Promise<AskResponse> {
  const res = await fetchWithTimeout(`${API_BASE}/api/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `Request failed (${res.status})`);
  }
  return res.json();
}

export async function fetchBookPage(
  bookId: number,
  pdfPage: number
): Promise<BookPageResponse> {
  const res = await fetchWithTimeout(
    `${API_BASE}/api/books/${bookId}/pages/${pdfPage}`,
    {
      method: "GET",
      cache: "no-store",
    },
    30000
  );
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `Failed to load book page (${res.status})`);
  }
  return res.json();
}

export function getBookPageImageUrl(
  bookId: number,
  pdfPage: number,
  dpi = 150,
  highlightChunkId?: number | null,
  highlightQuery?: string | null
): string {
  const params = new URLSearchParams({ dpi: String(dpi) });
  if (highlightChunkId && highlightChunkId > 0) {
    params.set("highlight_chunk_id", String(highlightChunkId));
  }
  const trimmedQuery = (highlightQuery || "").trim();
  if (trimmedQuery) {
    params.set("highlight_query", trimmedQuery.slice(0, 300));
  }
  return `${API_BASE}/api/books/${bookId}/pages/${pdfPage}/image?${params.toString()}`;
}

export function resolveBookPdfUrl(
  pdfUrl: string | null | undefined,
  pdfPage?: number
): string | null {
  if (!pdfUrl) return null;
  const full = /^https?:\/\//i.test(pdfUrl) ? pdfUrl : `${API_BASE}${pdfUrl}`;
  if (
    pdfPage &&
    pdfPage >= 1 &&
    !full.includes("#") &&
    !/\/pages\/\d+\/pdf(\?|$)/i.test(full)
  ) {
    return `${full}#page=${pdfPage}`;
  }
  return full;
}
