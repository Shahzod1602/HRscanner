"""
Resume text extraction.

Supports:
- PDF  via pdfplumber (falls back to pypdf)
- DOCX via python-docx
- DOC  via python-docx (best-effort; real .doc needs libreoffice)
- Fallback: returns empty string so scoring still runs on metadata
"""
from __future__ import annotations

import io
import logging
import textwrap

logger = logging.getLogger(__name__)


def extract_text(data: bytes, content_type: str, max_chars: int = 16000) -> str:
    """
    Extract text from resume bytes.

    Returns extracted text capped at `max_chars`, or an explanatory string
    on failure so the LLM still receives some signal.
    """
    if not data:
        return "[empty file]"

    try:
        if "pdf" in content_type:
            text = _extract_pdf(data)
        elif "wordprocessingml" in content_type or content_type.endswith("docx"):
            text = _extract_docx(data)
        elif "msword" in content_type or content_type.endswith("doc"):
            text = _extract_doc(data)
        else:
            # Unknown type – try PDF then DOCX heuristically
            text = _try_all(data)

        if not text or not text.strip():
            return "[unable to parse: no text extracted]"

        text = _clean(text)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n[...truncated]"
        return text

    except Exception as exc:
        logger.warning("Resume parsing error (%s): %s", content_type, exc)
        return f"[unable to parse: {exc}]"


# ------------------------------------------------------------------ #
# PDF                                                                   #
# ------------------------------------------------------------------ #

def _extract_pdf(data: bytes) -> str:
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = []
            for page in pdf.pages:
                t = page.extract_text()
                if t:
                    pages.append(t)
            return "\n".join(pages)
    except ImportError:
        pass

    # Fallback: pypdf
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(io.BytesIO(data))
        pages = [p.extract_text() or "" for p in reader.pages]
        return "\n".join(pages)
    except ImportError:
        raise RuntimeError("Neither pdfplumber nor pypdf is installed. Run: pip install pdfplumber")


# ------------------------------------------------------------------ #
# DOCX                                                                  #
# ------------------------------------------------------------------ #

def _extract_docx(data: bytes) -> str:
    from docx import Document  # type: ignore
    doc = Document(io.BytesIO(data))
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    # Also try tables
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    paragraphs.append(cell.text)
    return "\n".join(paragraphs)


# ------------------------------------------------------------------ #
# Legacy .doc                                                           #
# ------------------------------------------------------------------ #

def _extract_doc(data: bytes) -> str:
    # python-docx can sometimes open .doc files saved in compatibility mode
    try:
        return _extract_docx(data)
    except Exception:
        pass
    return "[unable to parse .doc: install LibreOffice and convert to PDF/DOCX first]"


# ------------------------------------------------------------------ #
# Fallback: try all parsers                                             #
# ------------------------------------------------------------------ #

def _try_all(data: bytes) -> str:
    for fn in (_extract_pdf, _extract_docx, _extract_doc):
        try:
            result = fn(data)
            if result and result.strip() and not result.startswith("[unable"):
                return result
        except Exception:
            continue
    return "[unable to parse: unknown format]"


# ------------------------------------------------------------------ #
# Text cleaning                                                          #
# ------------------------------------------------------------------ #

def _clean(text: str) -> str:
    lines = text.splitlines()
    cleaned = []
    prev_blank = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if not prev_blank:
                cleaned.append("")
            prev_blank = True
        else:
            cleaned.append(stripped)
            prev_blank = False
    return "\n".join(cleaned).strip()
