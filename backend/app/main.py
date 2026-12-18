from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.db import DatabaseClient
from app.gemini_client import AIClientProtocol, GeminiAIClient, GroqAIClient
from app.rag import answer_question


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


def create_app(
    settings: Settings | None = None,
    db_client: DatabaseClient | None = None,
    ai_client: AIClientProtocol | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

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
        return [
            BookOut(
                id=int(r["id"]),
                title=str(r["title"]),
                subject=str(r.get("subject") or ""),
                total_pages=int(r.get("total_pages") or 0),
                chunk_count=int(r.get("chunk_count") or 0),
            )
            for r in rows
        ]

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
