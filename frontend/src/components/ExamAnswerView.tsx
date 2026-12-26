"use client";

import { useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  BookMarked,
  BookOpen,
  Check,
  Copy,
  ChevronDown,
  ChevronUp,
} from "lucide-react";
import type { AskResponse, Book, SourceCitation } from "@/lib/api";
import {
  linkifyCitations,
  parseRefHref,
  type PageReferenceTarget,
} from "@/lib/citations";

interface ExamAnswerViewProps {
  question: string;
  response: AskResponse;
  books: Book[];
  onOpenReference: (ref: PageReferenceTarget) => void;
}

function formatPageText(src: SourceCitation): string {
  if (src.printed_page && src.printed_page !== String(src.pdf_page)) {
    return `Page ${src.printed_page} (PDF p. ${src.pdf_page})`;
  }
  return `Page ${src.printed_page || src.pdf_page}`;
}

export function ExamAnswerView({
  question,
  response,
  books,
  onOpenReference,
}: ExamAnswerViewProps) {
  const [copied, setCopied] = useState(false);
  const [expandedSources, setExpandedSources] = useState(true);

  const linkedMarkdown = useMemo(
    () => linkifyCitations(response.answer, response.sources, books),
    [response.answer, response.sources, books]
  );

  async function handleCopy() {
    await navigator.clipboard.writeText(response.answer);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
          <div>
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-600">
              Exam Answer
            </span>
            <h2 className="mt-1 text-lg font-semibold text-slate-900">
              {question}
            </h2>
          </div>

          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-600" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" />
                Copy Answer
              </>
            )}
          </button>
        </div>

        <article className="exam-prose max-w-none">
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              a({ href, children, ...props }) {
                const refTarget = parseRefHref(href, response.sources, books);
                if (refTarget) {
                  return (
                    <button
                      type="button"
                      onClick={() => onOpenReference(refTarget)}
                      title={`Open ${refTarget.bookTitle} — Page ${refTarget.printedPage || refTarget.pdfPage}`}
                      className="mx-0.5 inline-flex items-center gap-1 rounded-md border border-indigo-200 bg-indigo-50 px-1.5 py-0.5 align-baseline text-[0.82em] font-semibold text-indigo-700 transition hover:border-indigo-400 hover:bg-indigo-100 hover:text-indigo-900"
                    >
                      <BookOpen className="h-3 w-3 shrink-0" />
                      <span>{children}</span>
                    </button>
                  );
                }
                return (
                  <a
                    href={href}
                    target="_blank"
                    rel="noopener noreferrer"
                    {...props}
                  >
                    {children}
                  </a>
                );
              },
            }}
          >
            {linkedMarkdown}
          </ReactMarkdown>
        </article>
      </div>

      {response.sources.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <button
            type="button"
            onClick={() => setExpandedSources((prev) => !prev)}
            className="flex w-full items-center justify-between text-left"
          >
            <span className="flex items-center gap-2 text-sm font-semibold text-slate-800">
              <BookMarked className="h-4 w-4 text-indigo-600" />
              Textbook Page References ({response.sources.length})
              <span className="hidden text-xs font-normal text-slate-400 sm:inline">
                — Click any reference to open the book page
              </span>
            </span>
            {expandedSources ? (
              <ChevronUp className="h-4 w-4 text-slate-500" />
            ) : (
              <ChevronDown className="h-4 w-4 text-slate-500" />
            )}
          </button>

          {expandedSources && (
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              {response.sources.map((src, idx) => (
                <button
                  key={`${src.id}-${idx}`}
                  type="button"
                  onClick={() =>
                    onOpenReference({
                      bookId: src.book_id,
                      bookTitle: src.book_title,
                      pdfPage: src.pdf_page,
                      printedPage: src.printed_page,
                      highlightChunkId: src.id,
                      chapter: src.chapter,
                    })
                  }
                  className="group flex h-full flex-col rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 text-left transition hover:border-indigo-400 hover:bg-indigo-50/50 hover:shadow-sm focus:outline-none focus:ring-2 focus:ring-indigo-200"
                >
                  <div className="flex w-full flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900 group-hover:text-indigo-900">
                      {src.book_title}
                    </span>
                    <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-semibold text-indigo-800 group-hover:bg-indigo-600 group-hover:text-white">
                      {formatPageText(src)}
                    </span>
                  </div>
                  {src.chapter && (
                    <div className="mt-1 text-xs font-medium text-slate-500">
                      Chapter: {src.chapter}
                    </div>
                  )}
                  <p className="mt-2 flex-1 text-xs leading-relaxed text-slate-600">
                    {src.snippet}
                  </p>
                  <div className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 group-hover:text-indigo-800">
                    <BookOpen className="h-3.5 w-3.5" />
                    Open page to study
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
