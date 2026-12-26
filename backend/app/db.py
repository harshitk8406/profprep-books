from __future__ import annotations

import base64
import json
import math
import sqlite3
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class ChunkHit:
    id: int
    book_id: int
    book_title: str
    subject: str
    pdf_page: int
    printed_page: str
    chapter: str
    content: str
    score: float


def _normalize_turso_http_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://") :]
    return url


def _encode_hrana_arg(val: Any) -> dict[str, Any]:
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


def _decode_hrana_cell(cell: dict[str, Any]) -> Any:
    ctype = cell.get("type")
    if ctype == "null":
        return None
    if ctype == "integer":
        return int(cell["value"])
    if ctype == "float":
        return float(cell["value"])
    if ctype == "blob":
        raw_b64 = str(cell.get("base64", "")).strip()
        padding = "=" * (-len(raw_b64) % 4)
        return base64.b64decode(raw_b64 + padding)
    return cell.get("value")


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class DatabaseClient:
    """Unified async client supporting remote Turso HTTP pipeline and local SQLite fallback."""

    def __init__(self, database_url: str, auth_token: str = "", embedding_dim: int = 768):
        self.raw_url = database_url.strip()
        self.auth_token = auth_token.strip()
        self.embedding_dim = embedding_dim
        self.is_local = self.raw_url.startswith("file:") or self.raw_url == ":memory:"
        self._http_client: httpx.AsyncClient | None = None
        self._sqlite_conn: sqlite3.Connection | None = None

        if self.is_local:
            db_path = ":memory:" if self.raw_url == ":memory:" else self.raw_url[len("file:") :]
            self._sqlite_conn = sqlite3.connect(db_path, check_same_thread=False)
            self._sqlite_conn.row_factory = sqlite3.Row
            self._sqlite_conn.execute("PRAGMA foreign_keys = ON;")
        else:
            base_url = _normalize_turso_http_url(self.raw_url)
            headers = {"Content-Type": "application/json"}
            if self.auth_token:
                headers["Authorization"] = f"Bearer {self.auth_token}"
            self._http_client = httpx.AsyncClient(
                base_url=base_url,
                headers=headers,
                timeout=30.0,
            )

    async def close(self) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()
        if self._sqlite_conn is not None:
            self._sqlite_conn.close()

    async def execute(self, sql: str, args: list[Any] | tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if self.is_local:
            assert self._sqlite_conn is not None
            cur = self._sqlite_conn.execute(sql, tuple(args))
            if cur.description is None:
                self._sqlite_conn.commit()
                return []
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

        assert self._http_client is not None
        payload = {
            "requests": [
                {
                    "type": "execute",
                    "stmt": {
                        "sql": sql,
                        "args": [_encode_hrana_arg(v) for v in args],
                    },
                },
                {"type": "close"},
            ]
        }
        resp = await self._http_client.post("/v2/pipeline", json=payload)
        resp.raise_for_status()
        data = resp.json()
        first = data["results"][0]
        if first.get("type") == "error":
            err_msg = first.get("error", {}).get("message", "Unknown Turso SQL error")
            raise RuntimeError(f"Turso error: {err_msg}")
        result = first["response"]["result"]
        cols = [c["name"] for c in result.get("cols", [])]
        rows_out: list[dict[str, Any]] = []
        for raw_row in result.get("rows", []):
            rows_out.append(
                {col: _decode_hrana_cell(raw_row[i]) for i, col in enumerate(cols)}
            )
        return rows_out

    async def init_schema(self) -> None:
        """Create schema when running locally or ensure tables exist on Turso."""
        if self.is_local:
            await self.execute(
                """
                CREATE TABLE IF NOT EXISTS books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL UNIQUE,
                    subject TEXT DEFAULT '',
                    total_pages INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            await self.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                    pdf_page INTEGER NOT NULL,
                    printed_page TEXT NOT NULL,
                    chapter TEXT DEFAULT '',
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding TEXT NOT NULL
                );
                """
            )
            await self.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                USING fts5(content, chapter, content='chunks', content_rowid='id');
                """
            )
            await self.execute(
                """
                CREATE TABLE IF NOT EXISTS book_pages (
                    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                    pdf_page INTEGER NOT NULL,
                    pdf_blob BLOB NOT NULL,
                    PRIMARY KEY (book_id, pdf_page)
                );
                """
            )
            return

        await self.execute(
            """
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL UNIQUE,
                subject TEXT DEFAULT '',
                total_pages INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        await self.execute(
            f"""
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                pdf_page INTEGER NOT NULL,
                printed_page TEXT NOT NULL,
                chapter TEXT DEFAULT '',
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                embedding F32_BLOB({self.embedding_dim}) NOT NULL
            );
            """
        )
        await self.execute(
            "CREATE INDEX IF NOT EXISTS idx_chunks_book_id ON chunks(book_id);"
        )
        await self.execute(
            "CREATE INDEX IF NOT EXISTS idx_chunks_embedding ON chunks(libsql_vector_idx(embedding));"
        )
        await self.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
            USING fts5(content, chapter, content='chunks', content_rowid='id');
            """
        )
        await self.execute(
            """
            CREATE TABLE IF NOT EXISTS book_pages (
                book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
                pdf_page INTEGER NOT NULL,
                pdf_blob BLOB NOT NULL,
                PRIMARY KEY (book_id, pdf_page)
            );
            """
        )

    async def ping(self) -> bool:
        rows = await self.execute("SELECT 1 AS ok;")
        return bool(rows and rows[0].get("ok") == 1)

    async def list_books(self) -> list[dict[str, Any]]:
        return await self.execute(
            """
            SELECT
                b.id,
                b.title,
                b.subject,
                b.total_pages,
                COUNT(c.id) AS chunk_count
            FROM books b
            LEFT JOIN chunks c ON c.book_id = b.id
            GROUP BY b.id
            ORDER BY b.title ASC;
            """
        )

    async def get_book(self, book_id: int) -> dict[str, Any] | None:
        rows = await self.execute(
            """
            SELECT id, title, subject, total_pages
            FROM books
            WHERE id = ?
            LIMIT 1;
            """,
            [book_id],
        )
        return rows[0] if rows else None

    async def get_page_chunks(self, book_id: int, pdf_page: int) -> list[dict[str, Any]]:
        return await self.execute(
            """
            SELECT id, pdf_page, printed_page, chapter, chunk_index, content
            FROM chunks
            WHERE book_id = ? AND pdf_page = ?
            ORDER BY chunk_index ASC, id ASC;
            """,
            [book_id, pdf_page],
        )

    async def get_chunk_by_id(
        self, book_id: int, pdf_page: int, chunk_id: int
    ) -> dict[str, Any] | None:
        rows = await self.execute(
            """
            SELECT id, pdf_page, printed_page, chapter, chunk_index, content
            FROM chunks
            WHERE id = ? AND book_id = ? AND pdf_page = ?
            LIMIT 1;
            """,
            [chunk_id, book_id, pdf_page],
        )
        return rows[0] if rows else None

    async def get_book_ids_with_pages(self) -> set[int]:
        try:
            rows = await self.execute("SELECT DISTINCT book_id FROM book_pages;")
            return {int(r["book_id"]) for r in rows if r.get("book_id") is not None}
        except Exception:
            return set()

    async def has_book_pages(self, book_id: int) -> bool:
        try:
            rows = await self.execute(
                "SELECT 1 AS ok FROM book_pages WHERE book_id = ? LIMIT 1;",
                [book_id],
            )
            return bool(rows)
        except Exception:
            return False

    async def get_page_pdf_blob(self, book_id: int, pdf_page: int) -> bytes | None:
        try:
            rows = await self.execute(
                "SELECT pdf_blob FROM book_pages WHERE book_id = ? AND pdf_page = ? LIMIT 1;",
                [book_id, pdf_page],
            )
        except Exception:
            return None
        if not rows:
            return None
        blob = rows[0].get("pdf_blob")
        if isinstance(blob, (bytes, bytearray)):
            return bytes(blob)
        return None

    async def get_adjacent_text_pages(
        self, book_id: int, pdf_page: int
    ) -> tuple[int | None, int | None]:
        prev_rows = await self.execute(
            "SELECT MAX(pdf_page) AS p FROM chunks WHERE book_id = ? AND pdf_page < ?;",
            [book_id, pdf_page],
        )
        next_rows = await self.execute(
            "SELECT MIN(pdf_page) AS p FROM chunks WHERE book_id = ? AND pdf_page > ?;",
            [book_id, pdf_page],
        )
        prev_p = prev_rows[0]["p"] if prev_rows and prev_rows[0].get("p") is not None else None
        next_p = next_rows[0]["p"] if next_rows and next_rows[0].get("p") is not None else None
        return (int(prev_p) if prev_p is not None else None, int(next_p) if next_p is not None else None)

    async def vector_search(
        self,
        query_embedding: list[float],
        limit: int = 8,
        book_id: int | None = None,
    ) -> list[ChunkHit]:
        if self.is_local:
            sql = """
                SELECT c.id, c.book_id, b.title AS book_title, b.subject,
                       c.pdf_page, c.printed_page, c.chapter, c.content, c.embedding
                FROM chunks c
                JOIN books b ON b.id = c.book_id
            """
            params: list[Any] = []
            if book_id is not None:
                sql += " WHERE c.book_id = ?"
                params.append(book_id)
            rows = await self.execute(sql, params)
            scored: list[ChunkHit] = []
            for r in rows:
                emb = json.loads(r["embedding"]) if isinstance(r["embedding"], str) else []
                sim = _cosine_similarity(query_embedding, emb)
                scored.append(
                    ChunkHit(
                        id=int(r["id"]),
                        book_id=int(r["book_id"]),
                        book_title=str(r["book_title"]),
                        subject=str(r.get("subject") or ""),
                        pdf_page=int(r["pdf_page"]),
                        printed_page=str(r["printed_page"]),
                        chapter=str(r.get("chapter") or ""),
                        content=str(r["content"]),
                        score=sim,
                    )
                )
            scored.sort(key=lambda h: h.score, reverse=True)
            return scored[:limit]

        fetch_k = min(limit * 6, 80) if book_id is not None else limit
        vec_json = json.dumps(query_embedding)
        where_clause = "WHERE c.book_id = ?" if book_id is not None else ""
        sql = f"""
            SELECT c.id, c.book_id, b.title AS book_title, b.subject,
                   c.pdf_page, c.printed_page, c.chapter, c.content,
                   vector_distance_cos(c.embedding, vector32(?)) AS distance
            FROM vector_top_k('idx_chunks_embedding', vector32(?), ?) AS i
            JOIN chunks AS c ON c.rowid = i.id
            JOIN books AS b ON b.id = c.book_id
            {where_clause}
            ORDER BY distance ASC
            LIMIT ?;
        """
        params: list[Any] = [vec_json, vec_json, fetch_k]
        if book_id is not None:
            params.append(book_id)
        params.append(limit)
        rows = await self.execute(sql, params)

        hits: list[ChunkHit] = []
        for r in rows:
            dist = float(r.get("distance") or 0.0)
            sim = max(0.0, 1.0 - dist)
            hits.append(
                ChunkHit(
                    id=int(r["id"]),
                    book_id=int(r["book_id"]),
                    book_title=str(r["book_title"]),
                    subject=str(r.get("subject") or ""),
                    pdf_page=int(r["pdf_page"]),
                    printed_page=str(r["printed_page"]),
                    chapter=str(r.get("chapter") or ""),
                    content=str(r["content"]),
                    score=sim,
                )
            )
        return hits

    async def keyword_search(
        self,
        query_terms: list[str],
        limit: int = 8,
        book_id: int | None = None,
    ) -> list[ChunkHit]:
        """FTS5 keyword search fallback/complement for exact exam terminology."""
        cleaned = ["".join(ch for ch in t if ch.isalnum()) for t in query_terms]
        cleaned = [t for t in cleaned if len(t) >= 3][:8]
        if not cleaned:
            return []

        fts_expr = " OR ".join(f'"{t}"' for t in cleaned)
        try:
            if book_id is not None:
                sql = """
                    SELECT c.id, c.book_id, b.title AS book_title, b.subject,
                           c.pdf_page, c.printed_page, c.chapter, c.content,
                           bm25(chunks_fts) AS rank
                    FROM chunks_fts
                    JOIN chunks c ON c.id = chunks_fts.rowid
                    JOIN books b ON b.id = c.book_id
                    WHERE chunks_fts MATCH ? AND c.book_id = ?
                    ORDER BY rank ASC
                    LIMIT ?;
                """
                rows = await self.execute(sql, [fts_expr, book_id, limit])
            else:
                sql = """
                    SELECT c.id, c.book_id, b.title AS book_title, b.subject,
                           c.pdf_page, c.printed_page, c.chapter, c.content,
                           bm25(chunks_fts) AS rank
                    FROM chunks_fts
                    JOIN chunks c ON c.id = chunks_fts.rowid
                    JOIN books b ON b.id = c.book_id
                    WHERE chunks_fts MATCH ?
                    ORDER BY rank ASC
                    LIMIT ?;
                """
                rows = await self.execute(sql, [fts_expr, limit])
        except Exception:
            return []

        hits: list[ChunkHit] = []
        for idx, r in enumerate(rows):
            hits.append(
                ChunkHit(
                    id=int(r["id"]),
                    book_id=int(r["book_id"]),
                    book_title=str(r["book_title"]),
                    subject=str(r.get("subject") or ""),
                    pdf_page=int(r["pdf_page"]),
                    printed_page=str(r["printed_page"]),
                    chapter=str(r.get("chapter") or ""),
                    content=str(r["content"]),
                    score=1.0 / (idx + 1),
                )
            )
        return hits
