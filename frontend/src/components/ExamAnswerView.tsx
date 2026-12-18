"use client";

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { BookMarked, Check, Copy, ChevronDown, ChevronUp } from "lucide-react";
import type { AskResponse, SourceCitation } from "@/lib/api";

interface ExamAnswerViewProps {
  question: string;
  response: AskResponse;
}

function formatPageText(src: SourceCitation): string {
  if (src.printed_page && src.printed_page !== String(src.pdf_page)) {
    return `Page ${src.printed_page} (PDF p. ${src.pdf_page})`;
  }
  return `Page ${src.printed_page || src.pdf_page}`;
}

export function ExamAnswerView({ question, response }: ExamAnswerViewProps) {
  const [copied, setCopied] = useState(false);
  const [expandedSources, setExpandedSources] = useState(true);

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
          <ReactMarkdown remarkPlugins={[remarkGfm]}>
            {response.answer}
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
                <div
                  key={`${src.id}-${idx}`}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900">
                      {src.book_title}
                    </span>
                    <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
                      {formatPageText(src)}
                    </span>
                  </div>
                  {src.chapter && (
                    <div className="mt-1 text-xs font-medium text-slate-500">
                      Chapter: {src.chapter}
                    </div>
                  )}
                  <p className="mt-2 text-xs leading-relaxed text-slate-600">
                    {src.snippet}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
