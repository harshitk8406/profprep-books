export type ExamFormat = "short" | "medium" | "long";

export interface Book {
  id: number;
  title: string;
  subject: string;
  total_pages: number;
  chunk_count: number;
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
