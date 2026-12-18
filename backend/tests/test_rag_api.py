from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.db import DatabaseClient
from app.gemini_client import GroqAIClient
from app.main import create_app


class FakeAI:
    def __init__(self):
        self.last_system_prompt = ""
        self.last_user_prompt = ""

    async def embed_query(self, text: str) -> list[float]:
        t = text.lower()
        if "nephrotic" in t or "proteinuria" in t:
            return [0.95, 0.05, 0.0, 0.0]
        if "diabetes" in t or "insulin" in t:
            return [0.05, 0.95, 0.0, 0.0]
        return [0.5, 0.5, 0.0, 0.0]

    async def generate_exam_answer(self, system_prompt: str, user_prompt: str) -> str:
        self.last_system_prompt = system_prompt
        self.last_user_prompt = user_prompt
        return (
            "### Definition\n"
            "Nephrotic syndrome is characterized by heavy proteinuria (>3.5 g/day), hypoalbuminemia, and edema "
            "[Robbins Pathology, p. 912 (PDF p. 924)]."
        )


def _seed_db(db: DatabaseClient) -> None:
    import asyncio

    async def _run():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Robbins Pathology", "Pathology", 1400],
        )
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [2, "Harrison Medicine", "Medicine", 2800],
        )
        chunks = [
            (
                1,
                1,
                924,
                "912",
                "Renal Disease",
                0,
                "Nephrotic syndrome features massive proteinuria (>3.5 g/day), hypoalbuminemia, generalized edema, and hyperlipidemia.",
                json.dumps([0.96, 0.04, 0.0, 0.0]),
            ),
            (
                2,
                2,
                2410,
                "2400",
                "Endocrinology",
                0,
                "Type 1 diabetes mellitus results from autoimmune destruction of pancreatic beta cells leading to absolute insulin deficiency.",
                json.dumps([0.04, 0.96, 0.0, 0.0]),
            ),
        ]
        for cid, bid, pdf_p, prt_p, chap, cidx, content, emb in chunks:
            await db.execute(
                """
                INSERT INTO chunks (id, book_id, pdf_page, printed_page, chapter, chunk_index, content, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [cid, bid, pdf_p, prt_p, chap, cidx, content, emb],
            )
            await db.execute(
                "INSERT INTO chunks_fts (rowid, content, chapter) VALUES (?, ?, ?);",
                [cid, content, chap],
            )

    asyncio.run(_run())


def test_health_books_and_ask():
    db = DatabaseClient("file::memory:", embedding_dim=4)
    _seed_db(db)
    fake_ai = FakeAI()
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
    )
    app = create_app(settings=settings, db_client=db, ai_client=fake_ai)

    with TestClient(app) as client:
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"
        assert r_health.json()["ai_configured"] is True

        r_books = client.get("/api/books")
        assert r_books.status_code == 200
        books = r_books.json()
        assert len(books) == 2
        assert books[0]["title"] == "Harrison Medicine"
        assert books[1]["title"] == "Robbins Pathology"

        r_ask = client.post(
            "/api/ask",
            json={
                "question": "Explain nephrotic syndrome for 5 marks",
                "exam_format": "medium",
                "book_id": None,
            },
        )
        assert r_ask.status_code == 200
        body = r_ask.json()
        assert "p. 912" in body["answer"]
        assert len(body["sources"]) >= 1
        assert body["sources"][0]["book_title"] == "Robbins Pathology"
        assert body["sources"][0]["printed_page"] == "912"
        assert body["sources"][0]["pdf_page"] == 924
        assert "5-mark professional exam answer" in fake_ai.last_user_prompt

        # Filter to book_id=2 only
        r_filtered = client.post(
            "/api/ask",
            json={
                "question": "Describe diabetes mellitus",
                "exam_format": "long",
                "book_id": 2,
            },
        )
        assert r_filtered.status_code == 200
        filtered_sources = r_filtered.json()["sources"]
        assert all(s["book_id"] == 2 for s in filtered_sources)
        assert "10-15 mark full essay exam answer" in fake_ai.last_user_prompt


def test_groq_ai_client_chat_completion():
    import asyncio

    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "### Definition\nBeta blockers antagonize beta-adrenergic receptors [Katzung, p. 156]."
                        }
                    }
                ]
            },
        )

    async def _run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1",
            headers={"Authorization": "Bearer gsk_test_123"},
            transport=transport,
        ) as mock_http:
            client = GroqAIClient(
                api_key="gsk_test_123",
                chat_model="openai/gpt-oss-120b",
                embed_provider="none",
                http_client=mock_http,
            )
            return await client.generate_exam_answer("sys prompt", "user prompt")

    answer = asyncio.run(_run())
    assert "Katzung, p. 156" in answer
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["auth"] == "Bearer gsk_test_123"
    assert captured["body"]["model"] == "openai/gpt-oss-120b"
    assert captured["body"]["messages"][0]["role"] == "system"
    assert captured["body"]["messages"][1]["content"] == "user prompt"
