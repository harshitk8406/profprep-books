import type { Book, SourceCitation } from "./api";

export interface PageReferenceTarget {
  bookId: number;
  bookTitle: string;
  pdfPage: number;
  printedPage?: string;
  highlightChunkId?: number | null;
  highlightQuery?: string | null;
  chapter?: string;
}

const REF_HREF_PREFIX = "#open-ref/";

function normalizeTokens(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .split(" ")
    .filter((t) => t.length >= 3);
}

function bookScore(citationText: string, bookTitle: string): number {
  const citeTokens = normalizeTokens(citationText);
  const titleTokens = normalizeTokens(bookTitle);
  if (citeTokens.length === 0 || titleTokens.length === 0) return 0;

  let hits = 0;
  for (const token of citeTokens) {
    if (titleTokens.includes(token)) {
      hits += 1;
    } else if (
      token.length >= 4 &&
      titleTokens.some((t) => t.startsWith(token) || token.startsWith(t))
    ) {
      hits += 0.8;
    }
  }
  return hits;
}

function resolveCitation(
  rawInner: string,
  sources: SourceCitation[],
  books: Book[]
): PageReferenceTarget | null {
  const pdfMatch = rawInner.match(/PDF\s*p\.?\s*(\d+)/i);
  const explicitPdfPage = pdfMatch ? parseInt(pdfMatch[1], 10) : null;

  const pageMatch = rawInner.match(/\bpp?\.?\s*(\d+)/i);
  const printedPageStr = pageMatch ? pageMatch[1] : explicitPdfPage ? String(explicitPdfPage) : "";
  const numericPage = pageMatch ? parseInt(pageMatch[1], 10) : explicitPdfPage;

  if (!numericPage || Number.isNaN(numericPage) || numericPage < 1) {
    return null;
  }

  // Everything before the page indicator is usually the book title.
  const bookPart = rawInner.split(/\bpp?\.?\s*\d+/i)[0].trim();

  // 1. Prefer matching against cited sources from this answer so we also highlight the right chunk.
  if (sources.length > 0) {
    const distinctBooks = new Set(sources.map((s) => s.book_id));
    let best: { src: SourceCitation; score: number } | null = null;

    for (const src of sources) {
      const pageMatches =
        (explicitPdfPage !== null && src.pdf_page === explicitPdfPage) ||
        src.printed_page === printedPageStr ||
        src.pdf_page === numericPage;
      if (!pageMatches) continue;

      const tScore = bookPart ? bookScore(bookPart, src.book_title) : 0;
      const pdfBonus = explicitPdfPage !== null && src.pdf_page === explicitPdfPage ? 2 : 0;
      const total = tScore + pdfBonus + (distinctBooks.size === 1 ? 0.5 : 0);

      if (tScore > 0 || distinctBooks.size === 1 || pdfBonus > 0) {
        if (!best || total > best.score) {
          best = { src, score: total };
        }
      }
    }

    if (best) {
      return {
        bookId: best.src.book_id,
        bookTitle: best.src.book_title,
        pdfPage: best.src.pdf_page,
        printedPage: best.src.printed_page,
        highlightChunkId: best.src.id,
        chapter: best.src.chapter,
      };
    }
  }

  // 2. Fallback: match against all available books by title so any cited page can still open.
  if (books.length > 0) {
    let bestBook: { book: Book; score: number } | null = null;
    for (const book of books) {
      const score = bookPart ? bookScore(bookPart, book.title) : 0;
      if (score > 0 && (!bestBook || score > bestBook.score)) {
        bestBook = { book, score };
      }
    }
    if (bestBook) {
      const targetPage = explicitPdfPage ?? numericPage;
      if (bestBook.book.total_pages === 0 || targetPage <= bestBook.book.total_pages) {
        return {
          bookId: bestBook.book.id,
          bookTitle: bestBook.book.title,
          pdfPage: targetPage,
          printedPage: printedPageStr || String(targetPage),
          highlightChunkId: null,
        };
      }
    }
  }

  return null;
}

function extractClaimBeforeCitation(line: string, matchIndex: number): string {
  // Strip any previous markdown citation links / brackets on the same line, keeping the nearest claim sentence.
  const before = line
    .slice(0, matchIndex)
    .replace(/\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[[^\]]*\]/g, " ")
    .replace(/[*_`#>]+/g, " ")
    .replace(/^\s*[-•\d.)]+\s*/, "")
    .replace(/\s+/g, " ")
    .trim();

  if (!before) return "";
  // Take only the last sentence/clause leading up to this citation.
  const parts = before.split(/(?<=[.!?])\s+/);
  const last = (parts[parts.length - 1] || before).trim();
  return last.slice(-240).trim();
}

function linkifyLine(
  line: string,
  sources: SourceCitation[],
  books: Book[]
): string {
  // Split around inline code spans so we don't rewrite code.
  const segments = line.split(/(`[^`]*`)/g);
  return segments
    .map((seg, i) => {
      if (i % 2 === 1) return seg;
      return seg.replace(
        /\[([^\[\]\n]{3,160})\](?!\()/g,
        (full, inner: string, offset: number) => {
          if (!/\bpp?\.?\s*\d+/i.test(inner)) return full;
          const target = resolveCitation(inner, sources, books);
          if (!target) return full;
          const chunkSeg = target.highlightChunkId ? `/${target.highlightChunkId}` : "";
          const claim = extractClaimBeforeCitation(seg, offset);
          const query = claim ? `?q=${encodeURIComponent(claim)}` : "";
          const href = `${REF_HREF_PREFIX}${target.bookId}/${target.pdfPage}${chunkSeg}${query}`;
          return `[${inner}](${href})`;
        }
      );
    })
    .join("");
}

/**
 * Turns inline textbook citations like `[Katzung, p. 150]` into clickable
 * `#open-ref/...` markdown links while leaving fenced code and inline code untouched.
 */
export function linkifyCitations(
  markdown: string,
  sources: SourceCitation[],
  books: Book[]
): string {
  const lines = markdown.split("\n");
  let inFence = false;
  return lines
    .map((line) => {
      if (/^\s*```/.test(line)) {
        inFence = !inFence;
        return line;
      }
      if (inFence) return line;
      return linkifyLine(line, sources, books);
    })
    .join("\n");
}

export function parseRefHref(
  href: string | undefined,
  sources: SourceCitation[],
  books: Book[]
): PageReferenceTarget | null {
  if (!href || !href.startsWith(REF_HREF_PREFIX)) return null;
  const raw = href.slice(REF_HREF_PREFIX.length);
  const qIdx = raw.indexOf("?");
  const pathPart = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
  const queryPart = qIdx >= 0 ? raw.slice(qIdx + 1) : "";

  const parts = pathPart.split("/");
  const bookId = parseInt(parts[0] || "", 10);
  const pdfPage = parseInt(parts[1] || "", 10);
  const chunkId = parts[2] ? parseInt(parts[2], 10) : null;
  if (!bookId || !pdfPage || Number.isNaN(bookId) || Number.isNaN(pdfPage)) {
    return null;
  }

  let highlightQuery: string | null = null;
  if (queryPart) {
    const params = new URLSearchParams(queryPart);
    const q = params.get("q");
    if (q && q.trim()) {
      highlightQuery = q.trim();
    }
  }

  const matchedSrc =
    chunkId && !Number.isNaN(chunkId)
      ? sources.find((s) => s.id === chunkId)
      : sources.find((s) => s.book_id === bookId && s.pdf_page === pdfPage);
  const matchedBook = books.find((b) => b.id === bookId);

  return {
    bookId,
    bookTitle: matchedSrc?.book_title || matchedBook?.title || "Textbook",
    pdfPage,
    printedPage: matchedSrc?.printed_page || String(pdfPage),
    highlightChunkId: chunkId && !Number.isNaN(chunkId) ? chunkId : null,
    highlightQuery,
    chapter: matchedSrc?.chapter || "",
  };
}
