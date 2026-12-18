"use client";

import { BookOpen, Layers, FileText } from "lucide-react";
import type { Book, ExamFormat } from "@/lib/api";

interface BookSidebarProps {
  books: Book[];
  selectedBookId: number | null;
  onSelectBook: (bookId: number | null) => void;
  examFormat: ExamFormat;
  onSelectFormat: (format: ExamFormat) => void;
}

const FORMAT_OPTIONS: {
  id: ExamFormat;
  label: string;
  subtitle: string;
}[] = [
  { id: "short", label: "2–3 Marks", subtitle: "Crisp definition & viva points" },
  { id: "medium", label: "5 Marks", subtitle: "Structured short essay" },
  { id: "long", label: "10–15 Marks", subtitle: "Full prof exam answer + diagram" },
];

export function BookSidebar({
  books,
  selectedBookId,
  onSelectBook,
  examFormat,
  onSelectFormat,
}: BookSidebarProps) {
  return (
    <aside className="flex w-full flex-col gap-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm lg:w-80 lg:shrink-0">
      <div>
        <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500">
          <FileText className="h-4 w-4 text-indigo-600" />
          Exam Answer Format
        </div>
        <div className="grid grid-cols-3 gap-2 lg:grid-cols-1">
          {FORMAT_OPTIONS.map((opt) => {
            const active = examFormat === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                onClick={() => onSelectFormat(opt.id)}
                className={`rounded-xl border px-3 py-2.5 text-left transition ${
                  active
                    ? "border-indigo-600 bg-indigo-50 text-indigo-950 ring-1 ring-indigo-600"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                }`}
              >
                <div className="text-sm font-semibold">{opt.label}</div>
                <div className="hidden text-xs text-slate-500 lg:block">
                  {opt.subtitle}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      <div className="border-t border-slate-100 pt-5">
        <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-500">
          <BookOpen className="h-4 w-4 text-indigo-600" />
          Textbooks ({books.length})
        </div>

        <div className="flex max-h-80 flex-col gap-1.5 overflow-y-auto pr-1">
          <button
            type="button"
            onClick={() => onSelectBook(null)}
            className={`flex items-center justify-between rounded-xl px-3 py-2 text-left text-sm transition ${
              selectedBookId === null
                ? "bg-indigo-600 font-semibold text-white"
                : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            <span className="flex items-center gap-2">
              <Layers className="h-4 w-4" />
              All Books
            </span>
          </button>

          {books.length === 0 ? (
            <p className="rounded-xl bg-slate-50 p-3 text-xs text-slate-500">
              No books indexed yet. Run <code>ingest/ingest.py</code> on your PC
              to upload your PDFs to Turso.
            </p>
          ) : (
            books.map((book) => {
              const active = selectedBookId === book.id;
              return (
                <button
                  key={book.id}
                  type="button"
                  onClick={() => onSelectBook(book.id)}
                  className={`rounded-xl px-3 py-2 text-left transition ${
                    active
                      ? "bg-indigo-600 text-white"
                      : "text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  <div className="truncate text-sm font-medium">
                    {book.title}
                  </div>
                  <div
                    className={`text-xs ${
                      active ? "text-indigo-100" : "text-slate-400"
                    }`}
                  >
                    {book.total_pages} pages · {book.chunk_count} chunks
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
}
