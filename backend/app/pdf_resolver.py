from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import fitz  # PyMuPDF (optional on cloud free tier)
except ImportError:  # pragma: no cover
    fitz = None  # type: ignore[assignment]


def _normalize_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def has_pymupdf() -> bool:
    return fitz is not None


@dataclass
class ResolvedBookPDF:
    local_path: Path | None = None
    external_url: str | None = None

    @property
    def has_pdf(self) -> bool:
        return self.local_path is not None or bool(self.external_url)

    @property
    def can_render_page_image(self) -> bool:
        return self.local_path is not None and fitz is not None


class BookPDFResolver:
    """Safely maps indexed book titles to local PDFs (or optional external PDF URLs)."""

    def __init__(self, pdf_dir: str = "", book_pdf_urls_json: str = ""):
        self.pdf_dir = self._resolve_pdf_dir(pdf_dir)
        self.env_pdf_urls = self._parse_pdf_urls_json(book_pdf_urls_json)

    @staticmethod
    def _parse_pdf_urls_json(raw_json: str) -> dict[str, str]:
        if not raw_json.strip():
            return {}
        try:
            data = json.loads(raw_json)
            if not isinstance(data, dict):
                return {}
            out: dict[str, str] = {}
            for key, val in data.items():
                norm_key = _normalize_title(str(key))
                url = str(val or "").strip()
                if norm_key and url.startswith(("https://", "http://")):
                    out[norm_key] = url
            return out
        except Exception:
            return {}

    @staticmethod
    def _resolve_pdf_dir(raw_dir: str) -> Path | None:
        if raw_dir.strip():
            candidate = Path(raw_dir.strip()).expanduser().resolve()
            return candidate if candidate.is_dir() else None
        # Default to <repo>/ingest/books when running locally.
        default_dir = (Path(__file__).resolve().parents[2] / "ingest" / "books").resolve()
        return default_dir if default_dir.is_dir() else None

    def _load_config(self) -> dict[str, dict[str, Any]]:
        if self.pdf_dir is None:
            return {}
        cfg_file = self.pdf_dir / "books_config.json"
        if not cfg_file.is_file():
            return {}
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def resolve(self, book_title: str) -> ResolvedBookPDF:
        target = _normalize_title(book_title)
        if not target:
            return ResolvedBookPDF()

        env_url = self.env_pdf_urls.get(target)

        if self.pdf_dir is None:
            return ResolvedBookPDF(external_url=env_url)

        cfg = self._load_config()
        resolved_dir = self.pdf_dir.resolve()

        # 1. Exact title match in optional books_config.json
        for filename, meta in cfg.items():
            if not isinstance(meta, dict):
                continue
            cfg_title = _normalize_title(str(meta.get("title") or ""))
            if cfg_title and cfg_title == target:
                external_url = str(meta.get("pdf_url") or "").strip() or env_url
                candidate = (resolved_dir / filename).resolve()
                if (
                    candidate.parent == resolved_dir
                    and candidate.suffix.lower() == ".pdf"
                    and candidate.is_file()
                ):
                    return ResolvedBookPDF(local_path=candidate, external_url=external_url)
                if external_url:
                    return ResolvedBookPDF(external_url=external_url)

        # 2. Match local *.pdf files by normalized stem (same convention as ingest.py)
        for pdf_path in sorted(resolved_dir.glob("*.pdf")):
            if not pdf_path.is_file():
                continue
            stem_title = _normalize_title(
                pdf_path.stem.replace("_", " ").replace("-", " ")
            )
            if stem_title == target:
                meta = cfg.get(pdf_path.name, {})
                external_url = (
                    str(meta.get("pdf_url") or "").strip() or env_url
                    if isinstance(meta, dict)
                    else env_url
                )
                return ResolvedBookPDF(local_path=pdf_path, external_url=external_url)

        return ResolvedBookPDF(external_url=env_url)


_STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "are", "was",
    "were", "has", "have", "had", "not", "but", "can", "may", "also", "such",
    "which", "their", "there", "these", "those", "been", "being", "than", "then",
    "when", "where", "while", "more", "most", "both", "each", "other", "some",
    "its", "per", "via", "over", "under", "about", "after", "before", "between",
    "through", "during", "within", "without", "use", "used", "using",
}


def _norm_word(word: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", word.lower())


def _content_terms(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9]{3,}", text.lower())
        if t not in _STOP_WORDS
    }


def _match_word_stream(
    page_tokens: list[tuple[str, Any, int, int]],
    target_tokens: list[str],
    min_tokens: int = 3,
) -> list[tuple[Any, int, int]]:
    """Find contiguous word positions matching target_tokens (handles hyphenated line breaks)."""
    if not page_tokens or not target_tokens:
        return []

    n_page = len(page_tokens)
    n_target = len(target_tokens)
    anchor_len = min(5, n_target)

    def _align_from(start_pi: int, start_ci: int) -> list[int]:
        pi = start_pi
        ci = start_ci
        matched_indices: list[int] = []
        misses = 0
        max_misses = 6

        while pi < n_page and ci < n_target:
            pw = page_tokens[pi][0]
            cw = target_tokens[ci]

            if pw == cw:
                matched_indices.append(pi)
                pi += 1
                ci += 1
                misses = 0
                continue

            # Handle PDF hyphenation split across lines: "anti" + "hypertensive" == "antihypertensive"
            if pi + 1 < n_page and (pw + page_tokens[pi + 1][0]) == cw:
                matched_indices.append(pi)
                matched_indices.append(pi + 1)
                pi += 2
                ci += 1
                misses = 0
                continue

            # Handle reverse join (two target tokens merged in PDF extraction)
            if ci + 1 < n_target and pw == (cw + target_tokens[ci + 1]):
                matched_indices.append(pi)
                pi += 1
                ci += 2
                misses = 0
                continue

            # Small lookahead to bridge ligatures, superscripts, or stray symbols
            recovered = False
            for skip_p in range(1, 5):
                if pi + skip_p < n_page and page_tokens[pi + skip_p][0] == cw:
                    pi += skip_p
                    recovered = True
                    break
            if recovered:
                misses += 1
                if misses <= max_misses:
                    continue

            for skip_c in range(1, 4):
                if ci + skip_c < n_target and page_tokens[pi][0] == target_tokens[ci + skip_c]:
                    ci += skip_c
                    recovered = True
                    break
            if recovered:
                misses += 1
                if misses <= max_misses:
                    continue

            misses += 1
            if misses > max_misses:
                break
            pi += 1
            ci += 1

        return matched_indices

    # Try multiple anchor offsets inside the target text in case the first few words are noisy.
    candidate_offsets = [0]
    if n_target > 12:
        candidate_offsets.extend([6, 12, n_target // 4, n_target // 2])
    best: list[int] = []

    for c_off in candidate_offsets:
        if c_off + anchor_len > n_target:
            continue
        anchor_first = target_tokens[c_off]
        anchor_second = target_tokens[c_off + 1] if c_off + 1 < n_target else ""
        for p_idx in range(n_page):
            pw = page_tokens[p_idx][0]
            if pw != anchor_first:
                # Allow hyphen-joined anchor first word
                if not (p_idx + 1 < n_page and (pw + page_tokens[p_idx + 1][0]) == anchor_first):
                    continue
            if anchor_second and p_idx + 1 < n_page:
                nxt = page_tokens[p_idx + 1][0]
                if nxt != anchor_second and (pw + nxt) != anchor_first:
                    continue

            forward = _align_from(p_idx, c_off)
            if len(forward) > len(best):
                best = forward
                if len(best) >= int(n_target * 0.85):
                    break
        if len(best) >= int(n_target * 0.85):
            break

    if len(best) < min(min_tokens, n_target):
        return []

    return [(page_tokens[i][1], page_tokens[i][2], page_tokens[i][3]) for i in best]


def _group_rects_by_line(items: list[tuple[Any, int, int]]) -> list[Any]:
    """Merge consecutive word rectangles on the same text line without crossing columns."""
    if not items:
        return []

    merged: list[Any] = []
    cur_rect, cur_block, cur_line = fitz.Rect(items[0][0]), items[0][1], items[0][2]

    for rect, block_no, line_no in items[1:]:
        same_line = (
            block_no == cur_block
            and line_no == cur_line
            and abs(rect.y0 - cur_rect.y0) < 6.0
            and rect.x0 >= cur_rect.x0 - 2.0
            and (rect.x0 - cur_rect.x1) < 35.0
        )
        if same_line:
            cur_rect |= rect
        else:
            merged.append(cur_rect)
            cur_rect, cur_block, cur_line = fitz.Rect(rect), block_no, line_no

    merged.append(cur_rect)
    return merged


def _select_matching_sentences(chunk_text: str, query_text: str) -> list[str]:
    """Pick the sentence(s) inside chunk_text that best match an inline citation claim."""
    q_terms = _content_terms(query_text)
    if len(q_terms) < 2:
        return []

    raw_sentences = re.split(r"(?<=[.!?])\s+|\n{2,}", chunk_text.strip())
    scored: list[tuple[float, int, str]] = []
    for sent in raw_sentences:
        cleaned = sent.strip()
        if len(cleaned) < 20:
            continue
        s_terms = _content_terms(cleaned)
        if not s_terms:
            continue
        overlap = len(q_terms & s_terms)
        if overlap == 0:
            continue
        coverage = overlap / len(q_terms)
        if overlap >= 3 or (len(q_terms) <= 5 and coverage >= 0.4):
            scored.append((coverage + overlap * 0.05, overlap, cleaned))

    if not scored:
        return []
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    top_score = scored[0][0]
    return [s for sc, _, s in scored[:2] if sc >= max(0.35, top_score * 0.72)]


def _apply_highlights(
    page: Any,
    highlight_text: str,
    highlight_query: str = "",
) -> int:
    """Draw non-destructive translucent highlighter annotations onto an in-memory PDF page."""
    raw_words = page.get_text("words") or []
    if not raw_words or not highlight_text.strip():
        return 0

    page_tokens: list[tuple[str, Any, int, int]] = []
    for x0, y0, x1, y1, word, block_no, line_no, _ in raw_words:
        nw = _norm_word(word)
        if nw:
            page_tokens.append((nw, fitz.Rect(x0, y0, x1, y1), int(block_no), int(line_no)))

    if not page_tokens:
        return 0

    matched_sentences = (
        _select_matching_sentences(highlight_text, highlight_query)
        if highlight_query.strip()
        else []
    )
    count = 0

    # 1. Softly highlight the full cited chunk (so reader always sees full context).
    chunk_tokens = [t for t in (_norm_word(w) for w in highlight_text.split()) if t]
    chunk_items = _match_word_stream(page_tokens, chunk_tokens, min_tokens=4)
    chunk_rects = _group_rects_by_line(chunk_items)
    chunk_color = (1.0, 0.94, 0.42) if matched_sentences else (1.0, 0.90, 0.22)
    chunk_opacity = 0.28 if matched_sentences else 0.42

    for rect in chunk_rects:
        padded = fitz.Rect(rect.x0 - 1.0, rect.y0 - 0.5, rect.x1 + 1.0, rect.y1 + 0.5)
        annot = page.add_highlight_annot(padded)
        annot.set_colors(stroke=chunk_color)
        annot.set_opacity(chunk_opacity)
        annot.update()
        count += 1

    # 2. Brightly highlight the exact claim sentence(s) when clicked from an inline citation.
    for sentence in matched_sentences:
        sent_tokens = [t for t in (_norm_word(w) for w in sentence.split()) if t]
        sent_items = _match_word_stream(page_tokens, sent_tokens, min_tokens=3)
        for rect in _group_rects_by_line(sent_items):
            padded = fitz.Rect(rect.x0 - 1.0, rect.y0 - 0.5, rect.x1 + 1.0, rect.y1 + 0.5)
            annot = page.add_highlight_annot(padded)
            annot.set_colors(stroke=(1.0, 0.72, 0.10))
            annot.set_opacity(0.45)
            annot.update()
            count += 1

    return count


def render_pdf_bytes_png(
    pdf_bytes: bytes,
    dpi: int = 150,
    highlight_text: str = "",
    highlight_query: str = "",
) -> tuple[bytes, int]:
    """Render page 1 of a single-page PDF byte blob to PNG bytes with optional highlights."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed on this server.")

    safe_dpi = max(72, min(dpi, 220))
    scale = safe_dpi / 72.0

    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        total_pages = len(doc)
        if total_pages < 1:
            raise IndexError("Single-page PDF blob is empty.")
        page = doc[0]
        if highlight_text.strip():
            _apply_highlights(page, highlight_text, highlight_query=highlight_query)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, annots=True)
        return pix.tobytes("png"), total_pages


def extract_single_page_pdf(pdf_path: Path, pdf_page: int) -> bytes:
    """Extract a single 1-based page from a local PDF as compressed PDF bytes."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed on this server.")
    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        if pdf_page < 1 or pdf_page > total_pages:
            raise IndexError(f"Page {pdf_page} is out of range (1-{total_pages}).")
        out_doc = fitz.open()
        try:
            out_doc.insert_pdf(doc, from_page=pdf_page - 1, to_page=pdf_page - 1)
            return out_doc.tobytes(garbage=4, deflate=True)
        finally:
            out_doc.close()


def render_pdf_page_png(
    pdf_path: Path,
    pdf_page: int,
    dpi: int = 150,
    highlight_text: str = "",
    highlight_query: str = "",
) -> tuple[bytes, int]:
    """Render a 1-based PDF page to PNG bytes, optionally highlighting cited text."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed on this server.")

    safe_dpi = max(72, min(dpi, 220))
    scale = safe_dpi / 72.0

    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        if pdf_page < 1 or pdf_page > total_pages:
            raise IndexError(f"Page {pdf_page} is out of range (1-{total_pages}).")
        page = doc[pdf_page - 1]
        if highlight_text.strip():
            _apply_highlights(page, highlight_text, highlight_query=highlight_query)
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, annots=True)
        return pix.tobytes("png"), total_pages


def get_pdf_page_meta(pdf_path: Path, pdf_page: int) -> tuple[int, str, str]:
    """Return (total_pages, printed_page_label, chapter) for a page when text chunks are absent."""
    if fitz is None:
        return 0, str(pdf_page), ""
    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        if pdf_page < 1 or pdf_page > total_pages:
            return total_pages, str(pdf_page), ""
        page = doc[pdf_page - 1]
        label = (page.get_label() or "").strip()
        printed = label if label else str(pdf_page)
        chapter = ""
        toc = doc.get_toc(simple=True) or []
        best_page = 0
        for level, title, toc_page in toc:
            if level <= 2 and 1 <= toc_page <= pdf_page and toc_page >= best_page and title.strip():
                best_page = toc_page
                chapter = title.strip()
        return total_pages, printed, chapter
