from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.db import ChunkHit, DatabaseClient
from app.gemini_client import AIClientProtocol

ExamFormat = Literal["short", "medium", "long"]

FORMAT_INSTRUCTIONS: dict[ExamFormat, str] = {
    "short": (
        "Target a **2-3 mark short-note / viva answer**:\n"
        "- Start with a crisp 1-2 line **Definition**.\n"
        "- Provide **3-5 high-yield bullet points** with bold exam keywords.\n"
        "- End with **Book & Page References**."
    ),
    "medium": (
        "Target a **5-mark professional exam answer**:\n"
        "- **Definition / Introduction**\n"
        "- **Classification / Etiology / Core Principles** (use bullet points or a clean Markdown table if applicable)\n"
        "- **Mechanism / Pathophysiology / Detailed Points**\n"
        "- **Clinical / Practical Significance & Exam Pearl**\n"
        "- **Book & Page References**"
    ),
    "long": (
        "Target a **10-15 mark full essay exam answer**:\n"
        "- **Definition & Overview**\n"
        "- **Classification / Types**\n"
        "- **Etiology / Pathogenesis / Mechanism** (step-by-step)\n"
        "- **Key Features / Detailed Explanation** (use tables/numbered subheadings for readability)\n"
        "- **Diagnosis / Management / Applications** (as relevant to the textbook excerpts)\n"
        "- **Suggested Diagram / Flowchart to Draw in Exam** (describe briefly in bullets)\n"
        "- **Summary & Book Page References**"
    ),
}

SYSTEM_PROMPT = """You are an expert academic tutor preparing a student for professional university exams (prof exams).
You MUST answer strictly and faithfully using ONLY the provided textbook excerpts below.

Citation Rules (CRITICAL):
1. Every major claim, definition, list, or fact MUST include an inline citation with the exact book title and page number, e.g. `[Harrison's, p. 142]` or `[Book Title, p. 142 (PDF p. 156)]` when the printed page differs from the PDF page.
2. If the retrieved excerpts only partially cover the question, state clearly what is covered in the excerpts and do NOT invent facts or page numbers from outside the context.
3. If the excerpts do not contain the answer at all, clearly say: "I could not find this topic in the uploaded textbooks."
4. Keep formatting clean, scannable, and ready to memorize/write in a prof exam (clear Markdown headings, bold keywords, bullet lists, and tables where helpful)."""


@dataclass
class RAGResponse:
    answer: str
    sources: list[ChunkHit]


def _tokenize_for_fts(question: str) -> list[str]:
    stop = {
        "what", "when", "where", "which", "with", "that", "this", "from", "into",
        "about", "explain", "describe", "write", "note", "short", "long", "define",
        "discuss", "give", "list", "how", "why", "does", "have", "are", "the", "and",
        "for", "your", "prof", "exam", "mark", "marks",
    }
    tokens = re.findall(r"[A-Za-z0-9]{3,}", question.lower())
    return [t for t in tokens if t not in stop]


def _fuse_hits(
    vector_hits: list[ChunkHit],
    keyword_hits: list[ChunkHit],
    top_k: int,
) -> list[ChunkHit]:
    """Reciprocal Rank Fusion (RRF) combining semantic vector hits and FTS keyword hits."""
    rrf_k = 60.0
    scores: dict[int, float] = {}
    by_id: dict[int, ChunkHit] = {}

    for rank, hit in enumerate(vector_hits):
        by_id[hit.id] = hit
        scores[hit.id] = scores.get(hit.id, 0.0) + 1.0 / (rrf_k + rank + 1)

    for rank, hit in enumerate(keyword_hits):
        if hit.id not in by_id:
            by_id[hit.id] = hit
        scores[hit.id] = scores.get(hit.id, 0.0) + 0.85 / (rrf_k + rank + 1)

    ranked_ids = sorted(scores.keys(), key=lambda cid: scores[cid], reverse=True)[:top_k]
    fused: list[ChunkHit] = []
    for cid in ranked_ids:
        h = by_id[cid]
        fused.append(
            ChunkHit(
                id=h.id,
                book_id=h.book_id,
                book_title=h.book_title,
                subject=h.subject,
                pdf_page=h.pdf_page,
                printed_page=h.printed_page,
                chapter=h.chapter,
                content=h.content,
                score=round(scores[cid], 5),
            )
        )
    return fused


def _format_page_label(hit: ChunkHit) -> str:
    if hit.printed_page and hit.printed_page != str(hit.pdf_page):
        return f"p. {hit.printed_page} (PDF p. {hit.pdf_page})"
    return f"p. {hit.printed_page or hit.pdf_page}"


def _build_user_prompt(question: str, exam_format: ExamFormat, hits: list[ChunkHit]) -> str:
    context_blocks: list[str] = []
    for idx, hit in enumerate(hits, start=1):
        page_label = _format_page_label(hit)
        chapter_part = f" | Chapter: {hit.chapter}" if hit.chapter else ""
        context_blocks.append(
            f"[Excerpt {idx}] Book: {hit.book_title} | Page: {page_label}{chapter_part}\n"
            f"{hit.content.strip()}"
        )
    joined_context = "\n\n---\n\n".join(context_blocks)
    format_guide = FORMAT_INSTRUCTIONS[exam_format]

    return (
        f"Student Question:\n{question}\n\n"
        f"Answer Structure Requirement:\n{format_guide}\n\n"
        f"Retrieved Textbook Excerpts:\n{joined_context}"
    )


_JOURNAL_CITE_RE = re.compile(
    r"\b(?:19|20)\d{2}\s*;\s*\d+\s*(?:\([^)]*\))?\s*:\s*S?\d+", re.I
)
_ET_AL_RE = re.compile(r"\bet al\s*[:.,]", re.I)


def _is_bibliography_chunk(text: str) -> bool:
    """Detect chapter REFERENCES / bibliography chunks that shouldn't crowd out real content."""
    compact = re.sub(r"\s+", " ", text)
    cite_hits = len(_JOURNAL_CITE_RE.findall(compact))
    et_al_hits = len(_ET_AL_RE.findall(compact))
    has_ref_header = bool(re.search(r"(?:^|\n)\s*REFERENCES\s*(?:\n|$)", text))
    # Roughly estimate whether citations dominate the chunk (> ~250 chars per cite or explicit header).
    if has_ref_header and (cite_hits >= 2 or et_al_hits >= 2):
        return True
    if cite_hits >= 4:
        return True
    if cite_hits >= 3 and et_al_hits >= 2:
        return True
    if cite_hits >= 3 and len(compact) < 1650 and et_al_hits >= 1:
        return True
    return False


def _filter_non_bibliography(hits: list[ChunkHit]) -> list[ChunkHit]:
    return [h for h in hits if not _is_bibliography_chunk(h.content)]


async def answer_question(
    db: DatabaseClient,
    ai: AIClientProtocol,
    question: str,
    exam_format: ExamFormat = "medium",
    book_id: int | None = None,
    top_k: int = 8,
) -> RAGResponse:
    query_embedding = await ai.embed_query(question)
    fetch_limit = max(top_k * 3, 18)
    raw_vector_hits = await db.vector_search(
        query_embedding, limit=fetch_limit, book_id=book_id
    )
    raw_keyword_hits = await db.keyword_search(
        _tokenize_for_fts(question), limit=fetch_limit, book_id=book_id
    )

    vector_hits = _filter_non_bibliography(raw_vector_hits) or raw_vector_hits
    keyword_hits = _filter_non_bibliography(raw_keyword_hits) or raw_keyword_hits
    fused_hits = _fuse_hits(vector_hits, keyword_hits, top_k=top_k)

    if not fused_hits:
        return RAGResponse(
            answer=(
                "I could not find any matching passages in the uploaded textbooks for this question. "
                "Try rephrasing with key textbook terms or switching the book filter to **All Books**."
            ),
            sources=[],
        )

    user_prompt = _build_user_prompt(question, exam_format, fused_hits)
    answer = await ai.generate_exam_answer(SYSTEM_PROMPT, user_prompt)
    return RAGResponse(answer=answer, sources=fused_hits)
