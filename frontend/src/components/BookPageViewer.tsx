"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileImage,
  FileText,
  Highlighter,
  Loader2,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  fetchBookPage,
  getBookPageImageUrl,
  resolveBookPdfUrl,
  type BookPageResponse,
  type PageChunk,
} from "@/lib/api";
import type { PageReferenceTarget } from "@/lib/citations";

interface BookPageViewerProps {
  target: PageReferenceTarget | null;
  onClose: () => void;
}

type ViewMode = "pdf" | "text";

const STOP_WORDS = new Set([
  "the", "and", "for", "with", "that", "this", "from", "into", "are", "was",
  "were", "has", "have", "had", "not", "but", "can", "may", "also", "such",
  "which", "their", "there", "these", "those", "been", "being", "than", "then",
  "when", "where", "while", "more", "most", "both", "each", "other", "some",
  "its", "per", "via", "over", "under", "about", "after", "before", "between",
  "through", "during", "within", "without", "use", "used", "using",
]);

function contentTerms(text: string): Set<string> {
  const matches = text.toLowerCase().match(/[a-z0-9]{3,}/g) || [];
  const out = new Set<string>();
  for (const m of matches) {
    if (!STOP_WORDS.has(m)) out.add(m);
  }
  return out;
}

function renderChunkWithSentenceHighlight(
  text: string,
  highlightQuery: string | null
) {
  if (!highlightQuery) return text;
  const qTerms = contentTerms(highlightQuery);
  if (qTerms.size < 2) return text;

  const parts = text.split(/((?<=[.!?])\s+|\n{2,})/);
  const scored: { idx: number; score: number }[] = [];
  for (let i = 0; i < parts.length; i += 2) {
    const sent = (parts[i] || "").trim();
    if (sent.length < 20) continue;
    const sTerms = contentTerms(sent);
    if (sTerms.size === 0) continue;
    let overlap = 0;
    sTerms.forEach((t) => {
      if (qTerms.has(t)) overlap += 1;
    });
    if (overlap === 0) continue;
    const coverage = overlap / qTerms.size;
    if (overlap >= 3 || (qTerms.size <= 5 && coverage >= 0.4)) {
      scored.push({ idx: i, score: coverage + overlap * 0.05 });
    }
  }
  if (scored.length === 0) return text;
  scored.sort((a, b) => b.score - a.score);
  const topScore = scored[0].score;
  const markedIndices = new Set(
    scored
      .slice(0, 2)
      .filter((s) => s.score >= Math.max(0.35, topScore * 0.72))
      .map((s) => s.idx)
  );

  return parts.map((part, idx) =>
    markedIndices.has(idx) ? (
      <mark
        key={idx}
        className="rounded bg-amber-300/75 px-0.5 text-slate-950"
      >
        {part}
      </mark>
    ) : (
      <span key={idx}>{part}</span>
    )
  );
}

function buildRenderSegments(
  chunks: PageChunk[],
  highlightChunkId: number | null
): { id: number; text: string; isHighlighted: boolean }[] {
  return chunks
    .map((chunk, i) => {
      let text = chunk.content;
      const isHighlighted =
        highlightChunkId !== null && chunk.id === highlightChunkId;
      if (i > 0 && chunk.overlap_with_prev > 0 && !isHighlighted) {
        text = text.slice(chunk.overlap_with_prev).trimStart();
      }
      const next = chunks[i + 1];
      if (
        next &&
        next.overlap_with_prev > 0 &&
        highlightChunkId !== null &&
        next.id === highlightChunkId
      ) {
        const trim = Math.min(next.overlap_with_prev, text.length);
        text = text.slice(0, text.length - trim).trimEnd();
      }
      return { id: chunk.id, text, isHighlighted };
    })
    .filter((s) => s.text.length > 0);
}

export function BookPageViewer({ target, onClose }: BookPageViewerProps) {
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [pageInput, setPageInput] = useState<string>("1");
  const [pageData, setPageData] = useState<BookPageResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [viewMode, setViewMode] = useState<ViewMode>("text");
  const [hasChosenMode, setHasChosenMode] = useState(false);
  const [zoom, setZoom] = useState(100);
  const [fontSize, setFontSize] = useState(15);
  const [loadedImgUrl, setLoadedImgUrl] = useState<string | null>(null);
  const [errorImgUrl, setErrorImgUrl] = useState<string | null>(null);

  const highlightRef = useRef<HTMLDivElement | null>(null);
  const scrollAreaRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  const targetKey = target
    ? `${target.bookId}:${target.pdfPage}:${target.highlightChunkId ?? ""}`
    : "";
  const [syncedTargetKey, setSyncedTargetKey] = useState<string>(targetKey);

  // Sync page whenever a new reference target is clicked
  useEffect(() => {
    if (!target) return;
    setCurrentPage(target.pdfPage);
    setPageInput(String(target.pdfPage));
    setHasChosenMode(false);
    setErrorImgUrl(null);
    setError("");
    setSyncedTargetKey(targetKey);
  }, [target, targetKey]);

  // Fetch page metadata + reconstructed text from backend
  useEffect(() => {
    if (!target || syncedTargetKey !== targetKey) return;
    let cancelled = false;
    setLoading(true);
    setError("");

    fetchBookPage(target.bookId, currentPage)
      .then((data) => {
        if (cancelled) return;
        setPageData(data);
        setPageInput(String(data.pdf_page));
        if (!hasChosenMode) {
          setViewMode(data.has_pdf ? "pdf" : "text");
        } else if (!data.has_pdf && viewMode === "pdf") {
          setViewMode("text");
        }
        if (scrollAreaRef.current) {
          scrollAreaRef.current.scrollTop = 0;
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : "Could not load textbook page."
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target?.bookId, currentPage, syncedTargetKey, targetKey]);

  const activeHighlightChunkId = useMemo(() => {
    if (!target || currentPage !== target.pdfPage || !target.highlightChunkId) {
      return null;
    }
    return target.highlightChunkId;
  }, [target, currentPage]);

  const activeHighlightQuery = useMemo(() => {
    if (!activeHighlightChunkId || !target?.highlightQuery) return null;
    return target.highlightQuery;
  }, [activeHighlightChunkId, target?.highlightQuery]);

  const segments = useMemo(() => {
    if (!pageData) return [];
    return buildRenderSegments(pageData.chunks, activeHighlightChunkId);
  }, [pageData, activeHighlightChunkId]);

  const hasHighlightOnPage = segments.some((s) => s.isHighlighted);

  // Scroll highlighted passage into view in Study Text mode
  useEffect(() => {
    if (viewMode === "text" && hasHighlightOnPage && !loading) {
      const timer = setTimeout(() => {
        highlightRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }, 80);
      return () => clearTimeout(timer);
    }
  }, [viewMode, hasHighlightOnPage, loading, pageData?.pdf_page]);

  const goToPage = useCallback(
    (next: number) => {
      if (!target) return;
      const max = pageData?.total_pages || 0;
      const clamped = max > 0 ? Math.max(1, Math.min(max, next)) : Math.max(1, next);
      if (clamped !== currentPage) {
        setCurrentPage(clamped);
        setPageInput(String(clamped));
      }
    },
    [target, pageData?.total_pages, currentPage]
  );

  const goPrev = useCallback(() => {
    if (!pageData) return;
    if (viewMode === "text" && pageData.prev_text_page !== null) {
      goToPage(pageData.prev_text_page);
    } else if (pageData.prev_page !== null) {
      goToPage(pageData.prev_page);
    }
  }, [pageData, viewMode, goToPage]);

  const goNext = useCallback(() => {
    if (!pageData) return;
    if (viewMode === "text" && pageData.next_text_page !== null) {
      goToPage(pageData.next_text_page);
    } else if (pageData.next_page !== null) {
      goToPage(pageData.next_page);
    }
  }, [pageData, viewMode, goToPage]);

  // Lock background scroll & enable keyboard shortcuts while drawer is open
  useEffect(() => {
    if (!target) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    function onKeyDown(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName;
      const isTyping =
        tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if (e.key === "Escape") {
        onClose();
      } else if (!isTyping && e.key === "ArrowLeft") {
        goPrev();
      } else if (!isTyping && e.key === "ArrowRight") {
        goNext();
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [target, onClose, goPrev, goNext]);

  const pageImageUrl =
    target && pageData?.can_render_image
      ? getBookPageImageUrl(
          target.bookId,
          currentPage,
          150,
          activeHighlightChunkId,
          activeHighlightQuery
        )
      : null;

  const imgError = Boolean(pageImageUrl && errorImgUrl === pageImageUrl);
  const imgLoading = Boolean(
    pageImageUrl && loadedImgUrl !== pageImageUrl && errorImgUrl !== pageImageUrl
  );

  // Handle cached images whose load event may fire before React attaches onLoad
  useEffect(() => {
    if (
      viewMode === "pdf" &&
      pageImageUrl &&
      imgRef.current?.complete &&
      imgRef.current.naturalWidth > 0 &&
      loadedImgUrl !== pageImageUrl
    ) {
      setLoadedImgUrl(pageImageUrl);
    }
  }, [viewMode, pageImageUrl, loadedImgUrl]);

  if (!target) return null;

  const canGoPrev =
    pageData !== null &&
    (viewMode === "text"
      ? pageData.prev_text_page !== null
      : pageData.prev_page !== null);
  const canGoNext =
    pageData !== null &&
    (viewMode === "text"
      ? pageData.next_text_page !== null
      : pageData.next_page !== null);

  const printedPage = pageData?.printed_page || target.printedPage || String(currentPage);
  const pageLabel =
    printedPage && printedPage !== String(currentPage)
      ? `Page ${printedPage} · PDF p. ${currentPage}`
      : `Page ${currentPage}`;

  const fullPdfUrl = resolveBookPdfUrl(pageData?.pdf_url, currentPage);

  function handlePageInputSubmit(e: React.FormEvent) {
    e.preventDefault();
    const parsed = parseInt(pageInput, 10);
    if (!Number.isNaN(parsed) && parsed >= 1) {
      goToPage(parsed);
    } else {
      setPageInput(String(currentPage));
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label="Textbook Page Viewer"
    >
      {/* Backdrop */}
      <button
        type="button"
        aria-label="Close book page viewer"
        onClick={onClose}
        className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px] transition-opacity"
      />

      {/* Slide-over drawer */}
      <div className="relative z-10 flex h-full w-full max-w-4xl flex-col bg-white shadow-2xl">
        {/* Header */}
        <header className="flex items-start justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-start gap-3">
            <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
              <BookOpen className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h2 className="truncate text-sm font-bold text-slate-900 sm:text-base">
                {pageData?.book_title || target.bookTitle}
              </h2>
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span className="rounded-full bg-indigo-100 px-2 py-0.5 font-semibold text-indigo-800">
                  {pageLabel}
                </span>
                {(pageData?.chapter || target.chapter) && (
                  <span className="truncate">
                    {pageData?.chapter || target.chapter}
                  </span>
                )}
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close viewer"
            className="rounded-lg p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-800"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        {/* Controls toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-4 py-2 sm:px-6">
          {/* Page nav */}
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={goPrev}
              disabled={!canGoPrev || loading}
              title="Previous page (Left Arrow)"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>

            <form
              onSubmit={handlePageInputSubmit}
              className="flex items-center gap-1.5 text-xs text-slate-600"
            >
              <input
                type="number"
                min={1}
                max={pageData?.total_pages || undefined}
                value={pageInput}
                onChange={(e) => setPageInput(e.target.value)}
                onBlur={() => setPageInput(String(currentPage))}
                aria-label="Jump to PDF page"
                className="h-8 w-16 rounded-lg border border-slate-300 bg-white px-2 text-center text-xs font-semibold text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
              />
              {pageData && pageData.total_pages > 0 && (
                <span className="whitespace-nowrap">
                  / {pageData.total_pages}
                </span>
              )}
            </form>

            <button
              type="button"
              onClick={goNext}
              disabled={!canGoNext || loading}
              title="Next page (Right Arrow)"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          {/* Right controls: view mode + zoom / font size + external PDF */}
          <div className="flex flex-wrap items-center gap-2">
            {pageData?.has_pdf && (
              <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
                <button
                  type="button"
                  onClick={() => {
                    setHasChosenMode(true);
                    setViewMode("pdf");
                  }}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    viewMode === "pdf"
                      ? "bg-indigo-600 text-white"
                      : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  <FileImage className="h-3.5 w-3.5" />
                  Book Page
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setHasChosenMode(true);
                    setViewMode("text");
                  }}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    viewMode === "text"
                      ? "bg-indigo-600 text-white"
                      : "text-slate-600 hover:bg-slate-100"
                  }`}
                >
                  <FileText className="h-3.5 w-3.5" />
                  Study Text
                </button>
              </div>
            )}

            {viewMode === "pdf" && pageData?.can_render_image && (
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-1 py-0.5">
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.max(60, z - 20))}
                  title="Zoom out"
                  className="rounded p-1 text-slate-600 hover:bg-slate-100"
                >
                  <ZoomOut className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setZoom(100)}
                  className="min-w-[2.75rem] text-center text-xs font-medium text-slate-700"
                  title="Reset zoom"
                >
                  {zoom}%
                </button>
                <button
                  type="button"
                  onClick={() => setZoom((z) => Math.min(220, z + 20))}
                  title="Zoom in"
                  className="rounded p-1 text-slate-600 hover:bg-slate-100"
                >
                  <ZoomIn className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {viewMode === "text" && (
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-1 py-0.5">
                <button
                  type="button"
                  onClick={() => setFontSize((s) => Math.max(12, s - 1))}
                  className="rounded px-2 py-0.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                  title="Decrease font size"
                >
                  A-
                </button>
                <button
                  type="button"
                  onClick={() => setFontSize((s) => Math.min(22, s + 1))}
                  className="rounded px-2 py-0.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                  title="Increase font size"
                >
                  A+
                </button>
              </div>
            )}

            {fullPdfUrl && (
              <a
                href={fullPdfUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                title="Open full PDF in new tab"
              >
                <ExternalLink className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Full PDF</span>
              </a>
            )}
          </div>
        </div>

        {/* Highlight banner when viewing a cited page */}
        {((viewMode === "text" && hasHighlightOnPage) ||
          (viewMode === "pdf" && pageImageUrl && activeHighlightChunkId)) && (
          <div className="flex items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-xs text-amber-900 sm:px-6">
            <span className="flex items-center gap-1.5 font-medium">
              <Highlighter className="h-3.5 w-3.5 text-amber-600" />
              {activeHighlightQuery
                ? "Cited passage highlighted in yellow (exact matching sentence in amber)"
                : "Cited passage is highlighted in yellow on this page"}
            </span>
            {viewMode === "text" && (
              <button
                type="button"
                onClick={() =>
                  highlightRef.current?.scrollIntoView({
                    behavior: "smooth",
                    block: "center",
                  })
                }
                className="font-semibold text-amber-800 underline hover:text-amber-950"
              >
                Jump to highlight
              </button>
            )}
          </div>
        )}

        {/* Content body */}
        <div
          ref={scrollAreaRef}
          className="flex-1 overflow-auto bg-slate-100 p-3 sm:p-6"
        >
          {loading && !pageData && (
            <div className="flex h-64 flex-col items-center justify-center gap-2 text-sm text-slate-500">
              <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
              Loading textbook page...
            </div>
          )}

          {error && (
            <div className="mx-auto flex max-w-lg items-start gap-3 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
              <AlertCircle className="mt-0.5 h-5 w-5 shrink-0" />
              <div>
                <p className="font-semibold">Could not load this page</p>
                <p className="mt-1 text-xs">{error}</p>
              </div>
            </div>
          )}

          {!error && pageData && viewMode === "pdf" && (
            <>
              {pageImageUrl && !imgError ? (
                <div className="flex min-h-full justify-center">
                  <div
                    className="relative rounded-lg bg-white shadow-md ring-1 ring-slate-200"
                    style={{ width: `${zoom}%`, maxWidth: zoom <= 100 ? "100%" : "none" }}
                  >
                    {imgLoading && (
                      <div className="absolute inset-0 flex items-center justify-center rounded-lg bg-white/75">
                        <Loader2 className="h-6 w-6 animate-spin text-indigo-600" />
                      </div>
                    )}
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      ref={imgRef}
                      src={pageImageUrl}
                      alt={`${pageData.book_title} page ${currentPage}`}
                      onLoad={() => setLoadedImgUrl(pageImageUrl)}
                      onError={() => setErrorImgUrl(pageImageUrl)}
                      className="block h-auto w-full rounded-lg"
                    />
                  </div>
                </div>
              ) : imgError ? (
                <div className="mx-auto max-w-md rounded-xl border border-amber-200 bg-amber-50 p-5 text-center text-sm text-amber-900">
                  <p className="font-semibold">Could not render PDF image for this page.</p>
                  <p className="mt-1 text-xs text-amber-800">
                    You can switch to Study Text or open the full PDF in a new tab.
                  </p>
                  <div className="mt-3 flex justify-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setHasChosenMode(true);
                        setViewMode("text");
                      }}
                      className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                    >
                      Switch to Study Text
                    </button>
                    {fullPdfUrl && (
                      <a
                        href={fullPdfUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        Open Full PDF
                      </a>
                    )}
                  </div>
                </div>
              ) : fullPdfUrl ? (
                <iframe
                  title={`${pageData.book_title} PDF`}
                  src={fullPdfUrl}
                  className="h-[calc(100vh-11rem)] w-full rounded-lg border border-slate-200 bg-white shadow-sm"
                />
              ) : null}
            </>
          )}

          {!error && pageData && viewMode === "text" && (
            <div className="relative mx-auto max-w-3xl rounded-2xl border border-slate-200 bg-white px-6 py-7 shadow-sm sm:px-10 sm:py-9">
              {loading && (
                <div className="absolute right-4 top-4 text-indigo-600">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              )}

              <div className="mb-5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3 text-xs text-slate-400">
                <span>{pageData.chapter || pageData.book_title}</span>
                <span className="font-semibold text-slate-500">{pageLabel}</span>
              </div>

              {pageData.is_empty_text ? (
                <div className="py-12 text-center text-sm text-slate-500">
                  <p className="font-medium text-slate-700">
                    No extracted text is stored for page {currentPage}.
                  </p>
                  <p className="mt-1 text-xs">
                    This page may be blank, a cover, or contain only scanned diagrams/images.
                  </p>
                  <div className="mt-4 flex flex-wrap justify-center gap-2">
                    {pageData.has_pdf && (
                      <button
                        type="button"
                        onClick={() => {
                          setHasChosenMode(true);
                          setViewMode("pdf");
                        }}
                        className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                      >
                        View Original Book Page
                      </button>
                    )}
                    {pageData.prev_text_page !== null && (
                      <button
                        type="button"
                        onClick={() => goToPage(pageData.prev_text_page!)}
                        className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        ← Page {pageData.prev_text_page}
                      </button>
                    )}
                    {pageData.next_text_page !== null && (
                      <button
                        type="button"
                        onClick={() => goToPage(pageData.next_text_page!)}
                        className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Page {pageData.next_text_page} →
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <div
                  className="space-y-4 whitespace-pre-wrap leading-relaxed text-slate-800"
                  style={{ fontSize: `${fontSize}px`, lineHeight: 1.72 }}
                >
                  {segments.map((seg) =>
                    seg.isHighlighted ? (
                      <div
                        key={seg.id}
                        ref={highlightRef}
                        className="rounded-xl border-l-4 border-amber-400 bg-amber-50/90 px-4 py-3 text-slate-900 shadow-sm"
                      >
                        {renderChunkWithSentenceHighlight(
                          seg.text,
                          activeHighlightQuery
                        )}
                      </div>
                    ) : (
                      <div key={seg.id}>{seg.text}</div>
                    )
                  )}
                </div>
              )}

              {/* Subtle bottom pagination */}
              <div className="mt-8 flex items-center justify-between border-t border-slate-100 pt-4 text-xs">
                <button
                  type="button"
                  onClick={goPrev}
                  disabled={!canGoPrev || loading}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 font-medium text-slate-600 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" />
                  Previous Page
                </button>
                <span className="text-slate-400">
                  Tip: Use ← / → arrow keys to flip pages
                </span>
                <button
                  type="button"
                  onClick={goNext}
                  disabled={!canGoNext || loading}
                  className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 font-medium text-slate-600 hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  Next Page
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
