"use client";

import { useCallback, useEffect, useState } from "react";
import { GraduationCap, Loader2, Send, Sparkles } from "lucide-react";
import {
  askQuestion,
  checkHealth,
  fetchBooks,
  type AskResponse,
  type Book,
  type ExamFormat,
} from "@/lib/api";
import { BookSidebar } from "@/components/BookSidebar";
import { BookPageViewer } from "@/components/BookPageViewer";
import { ExamAnswerView } from "@/components/ExamAnswerView";
import {
  ServerWakeBanner,
  type ServerStatus,
} from "@/components/ServerWakeBanner";
import type { PageReferenceTarget } from "@/lib/citations";

const SAMPLE_QUESTIONS = [
  "Define and classify nephrotic syndrome with clinical features",
  "Write a 5-mark note on pathogenesis and complications of shock",
  "Explain the mechanism of action and adverse effects of beta-blockers",
];

export default function HomePage() {
  const [serverStatus, setServerStatus] = useState<ServerStatus>("waking");
  const [serverError, setServerError] = useState<string>("");
  const [books, setBooks] = useState<Book[]>([]);
  const [selectedBookId, setSelectedBookId] = useState<number | null>(null);
  const [examFormat, setExamFormat] = useState<ExamFormat>("medium");

  const [question, setQuestion] = useState("");
  const [askedQuestion, setAskedQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [activeRef, setActiveRef] = useState<PageReferenceTarget | null>(null);

  const wakeAndLoadBooks = useCallback(async () => {
    setServerStatus("waking");
    setServerError("");
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        await checkHealth();
        const loadedBooks = await fetchBooks();
        setBooks(loadedBooks);
        setServerStatus("online");
        return;
      } catch (err) {
        if (attempt === 0) {
          await new Promise((resolve) => setTimeout(resolve, 3000));
          continue;
        }
        setServerStatus("error");
        setServerError(
          err instanceof Error ? err.message : "Could not reach backend"
        );
      }
    }
  }, []);

  useEffect(() => {
    wakeAndLoadBooks();
  }, [wakeAndLoadBooks]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed || loading) return;

    setLoading(true);
    setError("");
    setAskedQuestion(trimmed);
    try {
      const data = await askQuestion({
        question: trimmed,
        exam_format: examFormat,
        book_id: selectedBookId,
      });
      setResult(data);
      setServerStatus("online");
      if (books.length === 0) {
        fetchBooks()
          .then(setBooks)
          .catch(() => {});
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Something went wrong while querying textbooks."
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-sm">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">
                ProfPrep Textbook AI
              </h1>
              <p className="text-xs text-slate-500">
                Exam-structured answers grounded in your books with exact page numbers
              </p>
            </div>
          </div>

          <ServerWakeBanner
            status={serverStatus}
            errorMessage={serverError}
            onRetry={wakeAndLoadBooks}
          />
        </div>
      </header>

      <main className="mx-auto flex max-w-7xl flex-col gap-6 px-4 py-6 sm:px-6 lg:flex-row">
        <BookSidebar
          books={books}
          selectedBookId={selectedBookId}
          onSelectBook={setSelectedBookId}
          examFormat={examFormat}
          onSelectFormat={setExamFormat}
        />

        <section className="flex min-w-0 flex-1 flex-col gap-6">
          <form
            onSubmit={handleSubmit}
            className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
          >
            <label
              htmlFor="question-input"
              className="mb-2 block text-sm font-semibold text-slate-800"
            >
              Ask a Prof Exam Question
            </label>
            <textarea
              id="question-input"
              rows={3}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="e.g. Write a structured 5-mark answer on acute pancreatitis..."
              className="w-full resize-none rounded-xl border border-slate-300 bg-slate-50 px-4 py-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-indigo-600 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-100"
            />

            <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                {SAMPLE_QUESTIONS.map((sample) => (
                  <button
                    key={sample}
                    type="button"
                    onClick={() => setQuestion(sample)}
                    className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-600 hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-700"
                  >
                    <Sparkles className="h-3 w-3" />
                    {sample.slice(0, 38)}...
                  </button>
                ))}
              </div>

              <button
                type="submit"
                disabled={loading || !question.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {loading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Searching books...
                  </>
                ) : (
                  <>
                    <Send className="h-4 w-4" />
                    Get Exam Answer
                  </>
                )}
              </button>
            </div>
          </form>

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
              {error}
            </div>
          )}

          {result && (
            <ExamAnswerView
              question={askedQuestion}
              response={result}
              books={books}
              onOpenReference={setActiveRef}
            />
          )}
        </section>
      </main>

      <BookPageViewer target={activeRef} onClose={() => setActiveRef(null)} />
    </div>
  );
}
