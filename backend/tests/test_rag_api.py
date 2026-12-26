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


def test_book_page_endpoint_and_overlap_stitching():
    import asyncio

    db = DatabaseClient("file::memory:", embedding_dim=4)

    async def _seed():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Robbins Pathology", "Pathology", 100],
        )
        overlap = "massive proteinuria (>3.5 g/day), hypoalbuminemia, and edema."
        c0 = f"Intro to nephrotic syndrome. It features {overlap}"
        c1 = f"{overlap} Hyperlipidemia and lipiduria also occur."
        c2 = "Next page covers nephritic syndrome."
        rows = [
            (1, 1, 10, "6", "Renal Disease", 0, c0),
            (2, 1, 10, "6", "Renal Disease", 1, c1),
            (3, 1, 12, "8", "Renal Disease", 0, c2),
        ]
        for cid, bid, pdf_p, prt_p, chap, cidx, content in rows:
            await db.execute(
                """
                INSERT INTO chunks (id, book_id, pdf_page, printed_page, chapter, chunk_index, content, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [cid, bid, pdf_p, prt_p, chap, cidx, content, json.dumps([1.0, 0.0, 0.0, 0.0])],
            )

    asyncio.run(_seed())
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
        books_pdf_dir="/nonexistent-dir-for-test",
    )
    app = create_app(settings=settings, db_client=db, ai_client=FakeAI())

    with TestClient(app) as client:
        r_page = client.get("/api/books/1/pages/10")
        assert r_page.status_code == 200
        data = r_page.json()
        assert data["book_id"] == 1
        assert data["printed_page"] == "6"
        assert data["chapter"] == "Renal Disease"
        assert data["prev_page"] == 9
        assert data["next_page"] == 11
        assert data["prev_text_page"] is None
        assert data["next_text_page"] == 12
        assert data["is_empty_text"] is False
        assert data["has_pdf"] is False
        assert len(data["chunks"]) == 2
        assert data["chunks"][0]["overlap_with_prev"] == 0
        assert data["chunks"][1]["overlap_with_prev"] == len(
            "massive proteinuria (>3.5 g/day), hypoalbuminemia, and edema."
        )

        # Page with no text chunks still returns 200 with adjacent text page pointers
        r_blank = client.get("/api/books/1/pages/11")
        assert r_blank.status_code == 200
        blank = r_blank.json()
        assert blank["is_empty_text"] is True
        assert blank["prev_text_page"] == 10
        assert blank["next_text_page"] == 12

        # Missing PDF endpoints return 404 cleanly
        assert client.get("/api/books/1/pdf").status_code == 404
        assert client.get("/api/books/1/pages/10/image").status_code == 404

        # Error cases
        assert client.get("/api/books/999/pages/1").status_code == 404
        assert client.get("/api/books/1/pages/0").status_code == 400
        assert client.get("/api/books/1/pages/101").status_code == 400


def test_local_pdf_serving_and_page_image_render(tmp_path: Path):
    import asyncio
    import fitz

    pdf_path = tmp_path / "Sample_Book_Edition_1.pdf"
    doc = fitz.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Page 1 Pharmacology Intro")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Page 2 Beta Blockers")
    doc.save(pdf_path)
    doc.close()

    db = DatabaseClient("file::memory:", embedding_dim=4)

    async def _seed():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Sample Book Edition 1", "Pharmacology", 2],
        )

    asyncio.run(_seed())
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
        books_pdf_dir=str(tmp_path),
    )
    app = create_app(settings=settings, db_client=db, ai_client=FakeAI())

    with TestClient(app) as client:
        books = client.get("/api/books").json()
        assert books[0]["has_pdf"] is True
        assert books[0]["can_render_image"] is True
        assert books[0]["pdf_url"] == "/api/books/1/pdf"

        page = client.get("/api/books/1/pages/2").json()
        assert page["has_pdf"] is True
        assert page["can_render_image"] is True
        assert page["is_empty_text"] is True

        r_img = client.get("/api/books/1/pages/2/image?dpi=96")
        assert r_img.status_code == 200
        assert r_img.headers["content-type"] == "image/png"
        assert r_img.content.startswith(b"\x89PNG")

        r_pdf = client.get("/api/books/1/pdf")
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"
        assert r_pdf.content.startswith(b"%PDF")

        assert client.get("/api/books/1/pages/3/image").status_code == 400


def test_pdf_page_image_highlights_cited_chunk_and_sentence(tmp_path: Path):
    import asyncio
    import fitz

    pdf_path = tmp_path / "Highlight_Test_Book.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 100),
        "Alpha paragraph introduces drug receptors and ligand binding mechanisms clearly.",
    )
    page.insert_text(
        (72, 140),
        "Rasburicase alleviates high uric acid burden by converting uric acid into allantoin.",
    )
    doc.save(pdf_path)
    doc.close()

    chunk_text = (
        "Alpha paragraph introduces drug receptors and ligand binding mechanisms clearly. "
        "Rasburicase alleviates high uric acid burden by converting uric acid into allantoin."
    )
    db = DatabaseClient("file::memory:", embedding_dim=4)

    async def _seed():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Highlight Test Book", "Pharmacology", 1],
        )
        await db.execute(
            """
            INSERT INTO chunks (id, book_id, pdf_page, printed_page, chapter, chunk_index, content, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            [10, 1, 1, "1", "Ch 1", 0, chunk_text, json.dumps([1.0, 0.0, 0.0, 0.0])],
        )

    asyncio.run(_seed())
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
        books_pdf_dir=str(tmp_path),
    )
    app = create_app(settings=settings, db_client=db, ai_client=FakeAI())

    with TestClient(app) as client:
        plain = client.get("/api/books/1/pages/1/image?dpi=96")
        highlighted_chunk = client.get(
            "/api/books/1/pages/1/image?dpi=96&highlight_chunk_id=10"
        )
        highlighted_sentence = client.get(
            "/api/books/1/pages/1/image?dpi=96&highlight_chunk_id=10"
            "&highlight_query=Rasburicase%20converts%20uric%20acid%20into%20allantoin"
        )
        assert plain.status_code == 200
        assert highlighted_chunk.status_code == 200
        assert highlighted_sentence.status_code == 200
        assert highlighted_chunk.content != plain.content
        assert highlighted_sentence.content != highlighted_chunk.content


def test_bibliography_chunks_filtered_and_env_pdf_url_resolved():
    import asyncio
    from app.rag import _is_bibliography_chunk

    ref_chunk = (
        "770 SECTION VII Endocrine Drugs\n"
        "REFERENCES\n"
        "Action to Control Cardiovascular Risks in Diabetes Study Group: Effects of "
        "intensive glucose lowering in type 2 diabetes. N Engl J Med 2008;358:2545.\n"
        "Adler AI et al: Association of systolic blood pressure with complications. "
        "Br Med J 2000;321:412.\n"
        "ADVANCE Collaborative Group: Intensive blood glucose control. N Engl J Med 2008;358:2560."
    )
    ref_cont_chunk = (
        "P-1 therapies safe? Diabetes Care 2013;36:2118.\n"
        "Diabetes Prevention Program Research Group: Reduction in type 2 diabetes. "
        "N Engl J Med 2002;346:393.\n"
        "Bennett WL et al: Comparative effectiveness. Ann Intern Med 2011;154:602."
    )
    real_chunk = (
        "Metformin reduces hepatic gluconeogenesis and improves insulin sensitivity. "
        "It is first-line therapy for type 2 diabetes mellitus and does not cause weight gain "
        "or hypoglycemia when used as monotherapy (see Table 41-5)."
    )
    assert _is_bibliography_chunk(ref_chunk) is True
    assert _is_bibliography_chunk(ref_cont_chunk) is True
    assert _is_bibliography_chunk(real_chunk) is False

    db = DatabaseClient("file::memory:", embedding_dim=4)

    async def _seed():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Katzung Basic and Clinical Pharmacology 14th Edition 2018", "Pharmacology", 1264],
        )

    asyncio.run(_seed())
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
        books_pdf_dir="/nonexistent-dir-for-test",
        book_pdf_urls=json.dumps(
            {
                "Katzung Basic and Clinical Pharmacology 14th Edition 2018": "https://cdn.example.com/katzung.pdf"
            }
        ),
    )
    app = create_app(settings=settings, db_client=db, ai_client=FakeAI())

    with TestClient(app) as client:
        books = client.get("/api/books").json()
        assert books[0]["has_pdf"] is True
        assert books[0]["can_render_image"] is False
        assert books[0]["pdf_url"] == "https://cdn.example.com/katzung.pdf"

        page = client.get("/api/books/1/pages/96").json()
        assert page["has_pdf"] is True
        assert page["can_render_image"] is False
        assert page["pdf_url"] == "https://cdn.example.com/katzung.pdf"


def test_turso_book_pages_blob_render_and_highlight_without_local_pdf():
    import asyncio
    import fitz

    # Build a single-page PDF blob in memory (no file on disk!)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 100),
        "Thiazide diuretics inhibit sodium chloride reabsorption in the distal convoluted tubule.",
    )
    page.insert_text(
        (72, 140),
        "Loop diuretics inhibit the NKCC2 cotransporter in the thick ascending limb.",
    )
    single_pdf_bytes = doc.tobytes(garbage=4, deflate=True)
    doc.close()

    chunk_text = (
        "Thiazide diuretics inhibit sodium chloride reabsorption in the distal convoluted tubule. "
        "Loop diuretics inhibit the NKCC2 cotransporter in the thick ascending limb."
    )
    db = DatabaseClient("file::memory:", embedding_dim=4)

    async def _seed():
        await db.init_schema()
        await db.execute(
            "INSERT INTO books (id, title, subject, total_pages) VALUES (?, ?, ?, ?);",
            [1, "Cloud Only Textbook", "Pharmacology", 1],
        )
        await db.execute(
            """
            INSERT INTO chunks (id, book_id, pdf_page, printed_page, chapter, chunk_index, content, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            [42, 1, 1, "1", "Diuretics", 0, chunk_text, json.dumps([1.0, 0.0, 0.0, 0.0])],
        )
        await db.execute(
            "INSERT INTO book_pages (book_id, pdf_page, pdf_blob) VALUES (?, ?, ?);",
            [1, 1, single_pdf_bytes],
        )

    asyncio.run(_seed())
    settings = Settings(
        turso_database_url="file::memory:",
        groq_api_key="test-key",
        embedding_dimensions=4,
        books_pdf_dir="/nonexistent-dir-simulating-render",
    )
    app = create_app(settings=settings, db_client=db, ai_client=FakeAI())

    with TestClient(app) as client:
        books = client.get("/api/books").json()
        assert books[0]["has_pdf"] is True
        assert books[0]["can_render_image"] is True
        assert books[0]["pdf_url"] == "/api/books/1/pages/1/pdf"

        meta = client.get("/api/books/1/pages/1").json()
        assert meta["has_pdf"] is True
        assert meta["can_render_image"] is True
        assert meta["pdf_url"] == "/api/books/1/pages/1/pdf"

        plain_img = client.get("/api/books/1/pages/1/image?dpi=96")
        assert plain_img.status_code == 200
        assert plain_img.content.startswith(b"\x89PNG")

        hl_img = client.get(
            "/api/books/1/pages/1/image?dpi=96&highlight_chunk_id=42"
            "&highlight_query=Loop%20diuretics%20inhibit%20NKCC2%20cotransporter"
        )
        assert hl_img.status_code == 200
        assert hl_img.content.startswith(b"\x89PNG")
        assert hl_img.content != plain_img.content

        page_pdf = client.get("/api/books/1/pages/1/pdf")
        assert page_pdf.status_code == 200
        assert page_pdf.headers["content-type"] == "application/pdf"
        assert page_pdf.content.startswith(b"%PDF")


def test_decode_hrana_blob_handles_unpadded_base64():
    import base64
    from app.db import _decode_hrana_cell

    for payload in (b"%PDF-a", b"%PDF-ab", b"%PDF-abc"):
        unpadded = base64.b64encode(payload).decode("ascii").rstrip("=")
        decoded = _decode_hrana_cell({"type": "blob", "base64": unpadded})
        assert decoded == payload
