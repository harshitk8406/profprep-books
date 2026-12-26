"""
Upload individual compressed PDF pages to Turso (`book_pages` table)
so the production backend (Render Free, no local PDFs) can render the
exact original textbook pages with yellow/amber citation highlighting.

Resumable: re-running skips already uploaded pages.

Usage:
    python upload_pages.py --pdf-dir ./books
    python upload_pages.py --pdf-dir ./books --max-batch-mb 1.2
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
from dotenv import load_dotenv
from tqdm import tqdm

from ingest import TursoPipelineClient, load_books_metadata


def ensure_book_pages_table(turso: TursoPipelineClient) -> None:
    turso.execute(
        """
        CREATE TABLE IF NOT EXISTS book_pages (
            book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
            pdf_page INTEGER NOT NULL,
            pdf_blob BLOB NOT NULL,
            PRIMARY KEY (book_id, pdf_page)
        );
        """
    )


def execute_batch_with_retry(
    turso: TursoPipelineClient,
    statements: list[tuple[str, list[Any]]],
    max_retries: int = 5,
) -> None:
    for attempt in range(max_retries):
        try:
            turso.execute_many(statements)
            return
        except Exception as exc:
            if attempt + 1 >= max_retries:
                raise
            wait_s = min(30, 2 ** (attempt + 1))
            print(f"\n[warn] Turso batch error ({exc}); retrying in {wait_s}s...")
            time.sleep(wait_s)


def upload_pdf_pages(
    turso: TursoPipelineClient,
    pdf_path: Path,
    title: str,
    max_batch_bytes: int = 1_200_000,
    max_batch_pages: int = 12,
    reset: bool = False,
) -> None:
    rows = turso.execute("SELECT id FROM books WHERE title = ?;", [title])
    if not rows:
        print(f"[skip] Book '{title}' is not yet indexed in Turso (run ingest.py first).")
        return
    book_id = int(rows[0]["id"])

    if reset:
        turso.execute("DELETE FROM book_pages WHERE book_id = ?;", [book_id])
        existing_pages: set[int] = set()
    else:
        existing_rows = turso.execute(
            "SELECT pdf_page FROM book_pages WHERE book_id = ?;",
            [book_id],
        )
        existing_pages = {int(r["pdf_page"]) for r in existing_rows}

    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        pending_pages = [p for p in range(1, total_pages + 1) if p not in existing_pages]
        print(
            f"\nBook ID={book_id} '{title}' | Pages={total_pages} | "
            f"Already uploaded={len(existing_pages)} | Pending={len(pending_pages)}"
        )
        if not pending_pages:
            return

        batch: list[tuple[str, list[Any]]] = []
        batch_bytes = 0
        total_bytes = 0

        for pdf_page in tqdm(pending_pages, desc=f"Uploading {title[:32]}"):
            out_doc = fitz.open()
            try:
                out_doc.insert_pdf(doc, from_page=pdf_page - 1, to_page=pdf_page - 1)
                blob = out_doc.tobytes(garbage=4, deflate=True)
            finally:
                out_doc.close()

            # Flush before adding if this page would overflow the batch limit.
            if batch and (
                batch_bytes + len(blob) > max_batch_bytes or len(batch) >= max_batch_pages
            ):
                execute_batch_with_retry(turso, batch)
                batch = []
                batch_bytes = 0

            batch.append(
                (
                    """
                    INSERT OR REPLACE INTO book_pages (book_id, pdf_page, pdf_blob)
                    VALUES (?, ?, ?);
                    """,
                    [book_id, pdf_page, blob],
                )
            )
            batch_bytes += len(blob)
            total_bytes += len(blob)

            if len(batch) >= max_batch_pages or batch_bytes >= max_batch_bytes:
                execute_batch_with_retry(turso, batch)
                batch = []
                batch_bytes = 0

        if batch:
            execute_batch_with_retry(turso, batch)

        print(f"Uploaded {len(pending_pages)} pages ({total_bytes / (1024 * 1024):.1f} MB).")


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Upload single-page compressed PDFs to Turso for production viewing."
    )
    parser.add_argument("--pdf-dir", type=Path, required=True, help="Folder containing PDF books.")
    parser.add_argument("--max-batch-mb", type=float, default=1.2, help="Max raw MB per HTTP batch.")
    parser.add_argument("--max-batch-pages", type=int, default=12, help="Max pages per HTTP batch.")
    parser.add_argument("--reset", action="store_true", help="Re-upload all pages from scratch.")
    args = parser.parse_args()

    turso_url = os.environ["TURSO_DATABASE_URL"]
    turso_token = os.environ["TURSO_AUTH_TOKEN"]

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"No PDF files found in {args.pdf_dir}")

    metadata_map = load_books_metadata(args.pdf_dir)
    turso = TursoPipelineClient(turso_url, turso_token)
    try:
        ensure_book_pages_table(turso)
        for pdf_path in pdfs:
            meta = metadata_map.get(pdf_path.name, {})
            title = meta.get("title") or pdf_path.stem.replace("_", " ").replace("-", " ").strip()
            upload_pdf_pages(
                turso=turso,
                pdf_path=pdf_path,
                title=title,
                max_batch_bytes=max(250_000, int(args.max_batch_mb * 1024 * 1024)),
                max_batch_pages=max(1, args.max_batch_pages),
                reset=args.reset,
            )
        print("\nPage upload complete!")
    finally:
        turso.close()


if __name__ == "__main__":
    main()
