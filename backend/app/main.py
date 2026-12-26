from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.db import DatabaseClient
from app.gemini_client import AIClientProtocol, GeminiAIClient, GroqAIClient
from app.pdf_resolver import (
    BookPDFResolver,
    extract_single_page_pdf,
    get_pdf_page_meta,
    has_pymupdf,
    render_pdf_bytes_png,
    render_pdf_page_png,
)
from app.rag import answer_question


def _find_chunk_overlap(prev_text: str, curr_text: str, max_overlap: int = 260) -> int:
    """Return overlapping suffix/prefix character length between adjacent page chunks."""
    limit = min(max_overlap, len(prev_text), len(curr_text))
    for n in range(limit, 15, -1):
        if prev_text.endswith(curr_text[:n]):
            return n
    return 0


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    exam_format: Literal["short", "medium", "long"] = "medium"
    book_id: int | None = None


class SourceOut(BaseModel):
    id: int
    book_id: int
    book_title: str
    subject: str
    pdf_page: int
    printed_page: str
    chapter: str
    snippet: str
    score: float


class AskResponse(BaseModel):
    answer: str
    sources: list[SourceOut]


class BookOut(BaseModel):
    id: int
    title: str
    subject: str
    total_pages: int
    chunk_count: int
    has_pdf: bool = False
    can_render_image: bool = False
    pdf_url: str | None = None


class PageChunkOut(BaseModel):
    id: int
    chunk_index: int
    content: str
    overlap_with_prev: int = 0


class BookPageOut(BaseModel):
    book_id: int
    book_title: str
    subject: str
    pdf_page: int
    printed_page: str
    chapter: str
    total_pages: int
    prev_page: int | None = None
    next_page: int | None = None
    prev_text_page: int | None = None
    next_text_page: int | None = None
    has_pdf: bool = False
    can_render_image: bool = False
    pdf_url: str | None = None
    is_empty_text: bool = False
    chunks: list[PageChunkOut]


def create_app(
    settings: Settings | None = None,
    db_client: DatabaseClient | None = None,
    ai_client: AIClientProtocol | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    pdf_resolver = BookPDFResolver(cfg.books_pdf_dir, cfg.book_pdf_urls)

    def _pdf_info(book_id: int, book_title: str) -> tuple[bool, bool, str | None, object]:
        resolved = pdf_resolver.resolve(book_title)
        pdf_url: str | None = None
        if resolved.local_path is not None:
            pdf_url = f"/api/books/{book_id}/pdf"
        elif resolved.external_url:
            pdf_url = resolved.external_url
        return resolved.has_pdf, resolved.can_render_page_image, pdf_url, resolved

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = db_client or DatabaseClient(
            database_url=cfg.turso_database_url,
            auth_token=cfg.turso_auth_token,
            embedding_dim=cfg.embedding_dimensions,
        )
        await db.init_schema()
        app.state.db = db

        provider = cfg.llm_provider.strip().lower()
        if ai_client is not None:
            app.state.ai = ai_client
        elif provider == "gemini" and cfg.gemini_api_key:
            app.state.ai = GeminiAIClient(
                api_key=cfg.gemini_api_key,
                chat_model=cfg.gemini_chat_model,
                embed_provider=cfg.embed_provider,
                fastembed_model=cfg.fastembed_model,
                fastembed_threads=cfg.fastembed_threads,
                embed_model=cfg.gemini_embed_model,
                embedding_dimensions=cfg.embedding_dimensions,
            )
        elif provider == "groq" and cfg.groq_api_key:
            app.state.ai = GroqAIClient(
                api_key=cfg.groq_api_key,
                chat_model=cfg.groq_chat_model,
                embed_provider=cfg.embed_provider,
                fastembed_model=cfg.fastembed_model,
                fastembed_threads=cfg.fastembed_threads,
                embedding_dimensions=cfg.embedding_dimensions,
            )
        else:
            app.state.ai = None

        try:
            yield
        finally:
            if ai_client is None and app.state.ai is not None and hasattr(app.state.ai, "close"):
                await app.state.ai.close()
            if db_client is None:
                await db.close()

    app = FastAPI(
        title="ProfPrep Book RAG API",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Accept-Ranges", "Content-Range", "Content-Length"],
    )

    @app.get("/health")
    async def health():
        db: DatabaseClient = app.state.db
        db_ok = False
        try:
            db_ok = await db.ping()
        except Exception:
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "db": "connected" if db_ok else "error",
            "ai_configured": app.state.ai is not None,
        }

    @app.get("/api/books", response_model=list[BookOut])
    async def get_books():
        db: DatabaseClient = app.state.db
        rows = await db.list_books()
        turso_page_book_ids = await db.get_book_ids_with_pages()
        books_out: list[BookOut] = []
        for r in rows:
            bid = int(r["id"])
            title = str(r["title"])
            has_pdf, can_render_image, pdf_url, _ = _pdf_info(bid, title)
            if not has_pdf and bid in turso_page_book_ids:
                has_pdf = True
                can_render_image = has_pymupdf()
                pdf_url = f"/api/books/{bid}/pages/1/pdf"
            books_out.append(
                BookOut(
                    id=bid,
                    title=title,
                    subject=str(r.get("subject") or ""),
                    total_pages=int(r.get("total_pages") or 0),
                    chunk_count=int(r.get("chunk_count") or 0),
                    has_pdf=has_pdf,
                    can_render_image=can_render_image,
                    pdf_url=pdf_url,
                )
            )
        return books_out

    @app.get("/api/books/{book_id}/pages/{pdf_page}", response_model=BookPageOut)
    async def get_book_page(book_id: int, pdf_page: int):
        db: DatabaseClient = app.state.db
        book = await db.get_book(book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Book not found.")

        title = str(book["title"])
        total_pages = int(book.get("total_pages") or 0)
        if pdf_page < 1 or (total_pages > 0 and pdf_page > total_pages):
            raise HTTPException(
                status_code=400,
                detail=f"Page {pdf_page} is out of range (1-{total_pages or '?'}).",
            )

        has_pdf, can_render_image, pdf_url, resolved = _pdf_info(book_id, title)
        if not has_pdf and await db.has_book_pages(book_id):
            has_pdf = True
            can_render_image = has_pymupdf()
            pdf_url = f"/api/books/{book_id}/pages/{pdf_page}/pdf"

        rows = await db.get_page_chunks(book_id, pdf_page)
        prev_text_page, next_text_page = await db.get_adjacent_text_pages(book_id, pdf_page)

        chunks_out: list[PageChunkOut] = []
        prev_content = ""
        for row in rows:
            content = str(row["content"])
            overlap = _find_chunk_overlap(prev_content, content) if prev_content else 0
            chunks_out.append(
                PageChunkOut(
                    id=int(row["id"]),
                    chunk_index=int(row["chunk_index"]),
                    content=content,
                    overlap_with_prev=overlap,
                )
            )
            prev_content = content

        if rows:
            printed_page = str(rows[0].get("printed_page") or pdf_page)
            chapter = str(rows[0].get("chapter") or "")
        elif getattr(resolved, "local_path", None) is not None and can_render_image:
            pdf_total, printed_page, chapter = await run_in_threadpool(
                get_pdf_page_meta, resolved.local_path, pdf_page
            )
            if total_pages == 0 and pdf_total > 0:
                total_pages = pdf_total
        else:
            printed_page = str(pdf_page)
            chapter = ""

        prev_page = pdf_page - 1 if pdf_page > 1 else None
        next_page = (
            pdf_page + 1
            if (total_pages == 0 and next_text_page is not None) or (total_pages > 0 and pdf_page < total_pages)
            else None
        )

        return BookPageOut(
            book_id=book_id,
            book_title=title,
            subject=str(book.get("subject") or ""),
            pdf_page=pdf_page,
            printed_page=printed_page,
            chapter=chapter,
            total_pages=total_pages,
            prev_page=prev_page,
            next_page=next_page,
            prev_text_page=prev_text_page,
            next_text_page=next_text_page,
            has_pdf=has_pdf,
            can_render_image=can_render_image,
            pdf_url=pdf_url,
            is_empty_text=len(chunks_out) == 0,
            chunks=chunks_out,
        )

    @app.get("/api/books/{book_id}/pages/{pdf_page}/image")
    async def get_book_page_image(
        book_id: int,
        pdf_page: int,
        dpi: int = Query(default=150, ge=72, le=220),
        highlight_chunk_id: int | None = Query(default=None, ge=1),
        highlight_query: str = Query(default="", max_length=320),
    ):
        db: DatabaseClient = app.state.db
        book = await db.get_book(book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Book not found.")

        _, _, _, resolved = _pdf_info(book_id, str(book["title"]))
        local_path = getattr(resolved, "local_path", None)

        highlight_text = ""
        if highlight_chunk_id is not None:
            chunk = await db.get_chunk_by_id(book_id, pdf_page, highlight_chunk_id)
            if chunk is not None:
                highlight_text = str(chunk.get("content") or "")

        try:
            if local_path is not None:
                png_bytes, _ = await run_in_threadpool(
                    render_pdf_page_png,
                    local_path,
                    pdf_page,
                    dpi,
                    highlight_text,
                    highlight_query,
                )
            else:
                pdf_blob = await db.get_page_pdf_blob(book_id, pdf_page)
                if pdf_blob is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Original PDF page is not available on this server.",
                    )
                png_bytes, _ = await run_in_threadpool(
                    render_pdf_bytes_png,
                    pdf_blob,
                    dpi,
                    highlight_text,
                    highlight_query,
                )
        except HTTPException:
            raise
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        except IndexError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/api/books/{book_id}/pages/{pdf_page}/pdf")
    async def get_book_page_pdf(book_id: int, pdf_page: int):
        db: DatabaseClient = app.state.db
        book = await db.get_book(book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Book not found.")

        pdf_blob = await db.get_page_pdf_blob(book_id, pdf_page)
        if pdf_blob is None:
            _, _, _, resolved = _pdf_info(book_id, str(book["title"]))
            local_path = getattr(resolved, "local_path", None)
            if local_path is None:
                raise HTTPException(
                    status_code=404,
                    detail="Original PDF page is not available on this server.",
                )
            try:
                pdf_blob = await run_in_threadpool(
                    extract_single_page_pdf, local_path, pdf_page
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=501, detail=str(exc)) from exc
            except IndexError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        return Response(
            content=pdf_blob,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="book-{book_id}-page-{pdf_page}.pdf"',
                "Cache-Control": "public, max-age=3600",
            },
        )

    @app.get("/api/books/{book_id}/pdf")
    async def get_book_pdf(book_id: int):
        db: DatabaseClient = app.state.db
        book = await db.get_book(book_id)
        if book is None:
            raise HTTPException(status_code=404, detail="Book not found.")

        _, _, _, resolved = _pdf_info(book_id, str(book["title"]))
        local_path = getattr(resolved, "local_path", None)
        if local_path is None:
            raise HTTPException(
                status_code=404,
                detail="Original PDF file is not available on this server.",
            )

        return FileResponse(
            path=local_path,
            media_type="application/pdf",
            filename=local_path.name,
            content_disposition_type="inline",
        )

    @app.post("/api/ask", response_model=AskResponse)
    async def ask(req: AskRequest):
        db: DatabaseClient = app.state.db
        ai: AIClientProtocol | None = app.state.ai
        if ai is None:
            missing_var = "GEMINI_API_KEY" if cfg.llm_provider.strip().lower() == "gemini" else "GROQ_API_KEY"
            raise HTTPException(
                status_code=503,
                detail=f"{missing_var} is not configured on the backend.",
            )

        result = await answer_question(
            db=db,
            ai=ai,
            question=req.question.strip(),
            exam_format=req.exam_format,
            book_id=req.book_id,
            top_k=cfg.top_k_chunks,
        )
        return AskResponse(
            answer=result.answer,
            sources=[
                SourceOut(
                    id=s.id,
                    book_id=s.book_id,
                    book_title=s.book_title,
                    subject=s.subject,
                    pdf_page=s.pdf_page,
                    printed_page=s.printed_page,
                    chapter=s.chapter,
                    snippet=s.content[:450] + ("..." if len(s.content) > 450 else ""),
                    score=s.score,
                )
                for s in result.sources
            ],
        )

    return app


app = create_app()
