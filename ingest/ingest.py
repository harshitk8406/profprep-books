"""
Local PDF Ingestion Script for ProfPrep Book RAG.

Run this on your own PC (NOT on Render's 512 MB free tier) to parse large PDFs (~670 MB+),
generate Gemini embeddings in batches, and upload chunks + page numbers directly to Turso.

Usage:
    python ingest.py --pdf-dir ./books
    python ingest.py --pdf-dir ./books --subject "Medicine" --batch-size 20
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import httpx
from dotenv import load_dotenv
from tqdm import tqdm


@dataclass
class PageChunk:
    pdf_page: int
    printed_page: str
    chapter: str
    chunk_index: int
    content: str


def normalize_turso_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://") :]
    return url


def encode_arg(val: Any) -> dict[str, Any]:
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if isinstance(val, int):
        return {"type": "integer", "value": str(val)}
    if isinstance(val, float):
        return {"type": "float", "value": val}
    if isinstance(val, bytes):
        return {"type": "blob", "base64": base64.b64encode(val).decode("ascii")}
    return {"type": "text", "value": str(val)}


def decode_cell(cell: dict[str, Any]) -> Any:
    t = cell.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(cell["value"])
    if t == "float":
        return float(cell["value"])
    if t == "blob":
        raw_b64 = str(cell.get("base64", "")).strip()
        padding = "=" * (-len(raw_b64) % 4)
        return base64.b64decode(raw_b64 + padding)
    return cell.get("value")


class TursoPipelineClient:
    def __init__(self, url: str, auth_token: str):
        self.http = httpx.Client(
            base_url=normalize_turso_url(url),
            headers={
                "Authorization": f"Bearer {auth_token}",
                "Content-Type": "application/json",
            },
            timeout=60.0,
        )

    def close(self) -> None:
        self.http.close()

    def execute_many(self, statements: list[tuple[str, list[Any]]]) -> list[list[dict[str, Any]]]:
        requests = [
            {
                "type": "execute",
                "stmt": {"sql": sql, "args": [encode_arg(a) for a in args]},
            }
            for sql, args in statements
        ]
        requests.append({"type": "close"})

        resp = self.http.post("/v2/pipeline", json={"requests": requests})
        resp.raise_for_status()
        data = resp.json()

        outputs: list[list[dict[str, Any]]] = []
        for idx in range(len(statements)):
            res_item = data["results"][idx]
            if res_item.get("type") == "error":
                msg = res_item.get("error", {}).get("message", "Turso SQL error")
                raise RuntimeError(f"Turso error on statement {idx}: {msg}")
            result = res_item["response"]["result"]
            cols = [c["name"] for c in result.get("cols", [])]
            rows = [
                {col: decode_cell(raw_row[i]) for i, col in enumerate(cols)}
                for raw_row in result.get("rows", [])
            ]
            outputs.append(rows)
        return outputs

    def execute(self, sql: str, args: list[Any] | None = None) -> list[dict[str, Any]]:
        return self.execute_many([(sql, args or [])])[0]


def ensure_schema(
    turso: TursoPipelineClient,
    embedding_dim: int,
    reset_if_mismatch: bool = False,
) -> None:
    existing = turso.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chunks';"
    )
    if existing:
        table_sql = str(existing[0].get("sql") or "")
        expected_col = f"F32_BLOB({embedding_dim})"
        if expected_col not in table_sql:
            if not reset_if_mismatch:
                raise SystemExit(
                    f"Existing Turso 'chunks' table schema does not match {expected_col}.\n"
                    "Re-run with --reset to recreate the tables for the new embedding dimension."
                )
            print(f"Schema dimension changed; resetting Turso tables for {expected_col}...")
            turso.execute_many(
                [
                    ("DROP TABLE IF EXISTS chunks_fts;", []),
                    ("DROP INDEX IF EXISTS idx_chunks_embedding;", []),
                    ("DROP INDEX IF EXISTS idx_chunks_book_id;", []),
                    ("DROP TABLE IF EXISTS chunks;", []),
                    ("DROP TABLE IF EXISTS books;", []),
                ]
            )

    turso.execute_many(
        [
            (
                """
                CREATE TABLE IF NOT EXISTS books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL UNIQUE,
                    subject TEXT DEFAULT '',
                    total_pages INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                """,
                [],
            ),
            (
                f"""
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                    pdf_page INTEGER NOT NULL,
                    printed_page TEXT NOT NULL,
                    chapter TEXT DEFAULT '',
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding F32_BLOB({embedding_dim}) NOT NULL
                );
                """,
                [],
            ),
            ("CREATE INDEX IF NOT EXISTS idx_chunks_book_id ON chunks(book_id);", []),
            (
                "CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks(libsql_vector_idx(embedding));",
                [],
            ),
            (
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                USING fts5(content, chapter, content='chunks', content_rowid='id');
                """,
                [],
            ),
            (
                """
                CREATE TABLE IF NOT EXISTS book_pages (
                    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                    pdf_page INTEGER NOT NULL,
                    pdf_blob BLOB NOT NULL,
                    PRIMARY KEY (book_id, pdf_page)
                );
                """,
                [],
            ),
        ]
    )


def clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"-\n([a-z])", r"\1", text)  # join hyphenated line-breaks
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_page_into_chunks(
    text: str, max_chars: int = 1600, overlap: int = 180
) -> list[str]:
    """Chunk strictly within a single page so every chunk has an exact page citation."""
    if len(text) <= max_chars:
        return [text] if text else []

    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            split_at = text.rfind("\n\n", start + max_chars // 2, end)
            if split_at == -1:
                split_at = text.rfind(". ", start + max_chars // 2, end)
            if split_at != -1:
                end = split_at + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def build_chapter_lookup(doc: fitz.Document) -> dict[int, str]:
    """Map 1-based PDF page numbers to the latest TOC heading."""
    toc = doc.get_toc(simple=True) or []
    entries: list[tuple[int, str]] = []
    for level, title, page_num in toc:
        if level <= 2 and page_num >= 1 and title.strip():
            entries.append((page_num, title.strip()))
    entries.sort(key=lambda x: x[0])

    lookup: dict[int, str] = {}
    current = ""
    idx = 0
    for p in range(1, len(doc) + 1):
        while idx < len(entries) and entries[idx][0] <= p:
            current = entries[idx][1]
            idx += 1
        lookup[p] = current
    return lookup


def extract_pdf_chunks(
    pdf_path: Path,
    page_offset: int = 0,
    max_chars: int = 1600,
    overlap: int = 180,
) -> tuple[int, list[PageChunk], int]:
    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    chapter_map = build_chapter_lookup(doc)
    chunks: list[PageChunk] = []
    low_text_pages = 0

    for page_idx in range(total_pages):
        pdf_page = page_idx + 1
        page = doc[page_idx]
        raw_text = page.get_text("text") or ""
        cleaned = clean_text(raw_text)
        if len(cleaned) < 30:
            low_text_pages += 1
            continue

        label = (page.get_label() or "").strip()
        if label and label != str(pdf_page):
            printed_page = label
        elif page_offset != 0:
            printed_page = str(max(1, pdf_page - page_offset))
        else:
            printed_page = str(pdf_page)

        chapter = chapter_map.get(pdf_page, "")
        for c_idx, piece in enumerate(split_page_into_chunks(cleaned, max_chars, overlap)):
            chunks.append(
                PageChunk(
                    pdf_page=pdf_page,
                    printed_page=printed_page,
                    chapter=chapter,
                    chunk_index=c_idx,
                    content=piece,
                )
            )

    doc.close()
    return total_pages, chunks, low_text_pages


def embed_batch_with_retry(
    client: Any,
    model: str,
    dimensions: int,
    texts: list[str],
    max_retries: int = 6,
) -> list[list[float]]:
    from google.genai import types

    for attempt in range(max_retries):
        try:
            resp = client.models.embed_content(
                model=model,
                contents=texts,
                config=types.EmbedContentConfig(
                    output_dimensionality=dimensions,
                    task_type="RETRIEVAL_DOCUMENT",
                ),
            )
            return [list(e.values) for e in resp.embeddings]
        except Exception as exc:
            msg = str(exc)
            if "PerDay" in msg or "RequestsPerDay" in msg:
                raise RuntimeError(f"Gemini daily embedding quota exceeded: {msg}") from exc
            wait_s = min(60, 2 ** (attempt + 1))
            print(f"\n[warn] Embedding error ({exc}); retrying in {wait_s}s...")
            time.sleep(wait_s)
    raise RuntimeError("Exceeded max retries for Gemini embeddings.")


def embed_batch_local(local_model: Any, texts: list[str]) -> list[list[float]]:
    # FastEmbed models like BAAI/bge-small-en-v1.5 accept passage_embed and return float32 vectors.
    return [vec.tolist() for vec in local_model.passage_embed(texts, batch_size=32)]


def upsert_book(
    turso: TursoPipelineClient,
    title: str,
    subject: str,
    total_pages: int,
    reset: bool = False,
) -> tuple[int, set[tuple[int, int]]]:
    rows = turso.execute("SELECT id FROM books WHERE title = ?;", [title])
    if rows:
        book_id = int(rows[0]["id"])
        if reset:
            turso.execute(
                "DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE book_id = ?);",
                [book_id],
            )
            turso.execute("DELETE FROM chunks WHERE book_id = ?;", [book_id])
            turso.execute(
                "UPDATE books SET subject = ?, total_pages = ? WHERE id = ?;",
                [subject, total_pages, book_id],
            )
            return book_id, set()

        existing_rows = turso.execute(
            "SELECT pdf_page, chunk_index FROM chunks WHERE book_id = ?;",
            [book_id],
        )
        existing = {(int(r["pdf_page"]), int(r["chunk_index"])) for r in existing_rows}
        return book_id, existing

    turso.execute(
        "INSERT INTO books (title, subject, total_pages) VALUES (?, ?, ?);",
        [title, subject, total_pages],
    )
    created = turso.execute("SELECT id FROM books WHERE title = ?;", [title])
    return int(created[0]["id"]), set()


def insert_chunk_batch(
    turso: TursoPipelineClient,
    book_id: int,
    batch_chunks: list[PageChunk],
    embeddings: list[list[float]],
) -> None:
    insert_stmts: list[tuple[str, list[Any]]] = []
    for chunk, emb in zip(batch_chunks, embeddings):
        insert_stmts.append(
            (
                """
                INSERT INTO chunks (book_id, pdf_page, printed_page, chapter, chunk_index, content, embedding)
                VALUES (?, ?, ?, ?, ?, ?, vector32(?))
                RETURNING id;
                """,
                [
                    book_id,
                    chunk.pdf_page,
                    chunk.printed_page,
                    chunk.chapter,
                    chunk.chunk_index,
                    chunk.content,
                    json.dumps(emb),
                ],
            )
        )
    results = turso.execute_many(insert_stmts)

    fts_stmts: list[tuple[str, list[Any]]] = []
    for chunk, res_rows in zip(batch_chunks, results):
        row_id = int(res_rows[0]["id"])
        fts_stmts.append(
            (
                "INSERT INTO chunks_fts (rowid, content, chapter) VALUES (?, ?, ?);",
                [row_id, chunk.content, chunk.chapter],
            )
        )
    if fts_stmts:
        turso.execute_many(fts_stmts)


def load_books_metadata(pdf_dir: Path) -> dict[str, dict[str, Any]]:
    """Optional books_config.json mapping filename -> {title, subject, page_offset}."""
    cfg_file = pdf_dir / "books_config.json"
    if not cfg_file.exists():
        return {}
    return json.loads(cfg_file.read_text(encoding="utf-8"))


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Ingest textbook PDFs into Turso for ProfPrep RAG.")
    parser.add_argument("--pdf-dir", type=Path, required=True, help="Folder containing PDF books.")
    parser.add_argument("--subject", type=str, default="", help="Default subject label.")
    parser.add_argument("--batch-size", type=int, default=50, help="Chunks per embedding/DB batch.")
    parser.add_argument("--max-chars", type=int, default=1600, help="Max characters per chunk.")
    parser.add_argument("--delay", type=float, default=0.0, help="Seconds to pause between API batches.")
    parser.add_argument("--reset", action="store_true", help="Re-ingest all PDFs from scratch.")
    args = parser.parse_args()

    turso_url = os.environ["TURSO_DATABASE_URL"]
    turso_token = os.environ["TURSO_AUTH_TOKEN"]
    embed_provider = os.getenv("EMBED_PROVIDER", "fastembed").strip().lower()

    if embed_provider == "gemini":
        from google import genai

        gemini_key = os.environ["GEMINI_API_KEY"]
        embed_model = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
        embed_dim = int(os.getenv("EMBEDDING_DIMENSIONS", "768"))
        ai: Any = genai.Client(api_key=gemini_key)
        local_embedder: Any = None
    else:
        from fastembed import TextEmbedding

        embed_model = os.getenv("FASTEMBED_MODEL", "BAAI/bge-small-en-v1.5")
        embed_dim = int(os.getenv("EMBEDDING_DIMENSIONS", "384"))
        print(f"Loading local FastEmbed model '{embed_model}' (first run downloads ~67 MB)...")
        local_embedder = TextEmbedding(model_name=embed_model)
        ai = None

    pdfs = sorted(args.pdf_dir.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"No PDF files found in {args.pdf_dir}")

    metadata_map = load_books_metadata(args.pdf_dir)
    turso = TursoPipelineClient(turso_url, turso_token)

    try:
        print("Ensuring Turso schema & DiskANN vector index...")
        ensure_schema(turso, embed_dim, reset_if_mismatch=args.reset)

        for pdf_path in pdfs:
            meta = metadata_map.get(pdf_path.name, {})
            title = meta.get("title") or pdf_path.stem.replace("_", " ").replace("-", " ").strip()
            subject = meta.get("subject") or args.subject
            page_offset = int(meta.get("page_offset") or 0)

            print(f"\nExtracting: {pdf_path.name} -> '{title}'")
            total_pages, all_chunks, low_text_pages = extract_pdf_chunks(
                pdf_path, page_offset=page_offset, max_chars=args.max_chars
            )
            if low_text_pages > 0:
                print(
                    f"[warn] {low_text_pages}/{total_pages} pages had <30 chars (possibly blank or scanned images)."
                )

            book_id, existing = upsert_book(
                turso, title=title, subject=subject, total_pages=total_pages, reset=args.reset
            )
            pending = [c for c in all_chunks if (c.pdf_page, c.chunk_index) not in existing]
            print(
                f"Book ID={book_id} | Total chunks={len(all_chunks)} | Pending upload={len(pending)}"
            )
            if not pending:
                continue

            for i in tqdm(range(0, len(pending), args.batch_size), desc=title):
                batch = pending[i : i + args.batch_size]
                texts = [
                    f"Book: {title}\nChapter: {c.chapter}\nPage: {c.printed_page}\n\n{c.content}"
                    for c in batch
                ]
                if embed_provider == "gemini":
                    embeddings = embed_batch_with_retry(ai, embed_model, embed_dim, texts)
                else:
                    embeddings = embed_batch_local(local_embedder, texts)
                insert_chunk_batch(turso, book_id, batch, embeddings)
                if args.delay > 0:
                    time.sleep(args.delay)

        print("\nIngestion complete!")
    finally:
        turso.close()


if __name__ == "__main__":
    main()
