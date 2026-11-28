"""Turn downloaded files into text an assistant can read."""

from __future__ import annotations

import io
import logging
import mimetypes
from pathlib import PurePosixPath

from bs4 import BeautifulSoup

from .parsing.util import html_to_text

log = logging.getLogger(__name__)

TEXT_EXTS = {
    ".txt",
    ".md",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".py",
    ".java",
    ".js",
    ".ts",
    ".c",
    ".cpp",
    ".h",
    ".cs",
    ".rb",
    ".go",
    ".rs",
    ".sql",
    ".tex",
    ".ini",
    ".log",
    ".r",
    ".m",
    ".swift",
    ".kt",
}


def guess_extension(name: str, content_type: str | None) -> str:
    ext = PurePosixPath(name).suffix.lower()
    if ext:
        return ext
    if content_type:
        return mimetypes.guess_extension(content_type.split(";")[0].strip()) or ""
    return ""


def to_text(data: bytes, name: str, content_type: str | None = None) -> tuple[str | None, str]:
    """Return (text, method). `text` is None when the format is not supported."""
    ext = guess_extension(name, content_type)
    try:
        if ext == ".pdf":
            return _pdf(data), "pdf"
        if ext == ".docx":
            return _docx(data), "docx"
        if ext == ".pptx":
            return _pptx(data), "pptx"
        if ext in (".xlsx", ".xlsm"):
            return _xlsx(data), "xlsx"
        if ext in (".html", ".htm"):
            return html_to_text(BeautifulSoup(data.decode("utf-8", "replace"), "html.parser")), "html"
        if ext in TEXT_EXTS or (content_type or "").startswith("text/"):
            return data.decode("utf-8", "replace"), "text"
    except ImportError as exc:
        return None, f"missing optional dependency: {exc.name}"
    except Exception as exc:  # noqa: BLE001
        log.debug("Conversion failed for %s: %s", name, exc)
        return None, f"conversion failed: {type(exc).__name__}"
    return None, "unsupported format"


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for i, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(f"--- page {i} ---\n{text}")
    return "\n\n".join(pages)


def _docx(data: bytes) -> str:
    import docx

    doc = docx.Document(io.BytesIO(data))
    parts = []
    for para in doc.paragraphs:
        t = para.text.strip()
        if not t:
            continue
        style = (para.style.name or "").lower() if para.style is not None else ""
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            parts.append("#" * min(int(level), 6) + " " + t)
        elif "list" in style:
            parts.append("- " + t)
        else:
            parts.append(t)
    for table in doc.tables:
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        if rows:
            parts.append("\n".join(rows))
    return "\n\n".join(parts)


def _pptx(data: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    slides = []
    for i, slide in enumerate(prs.slides, start=1):
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text.strip())
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                texts.append(f"(notes) {notes}")
        slides.append(f"--- slide {i} ---\n" + "\n".join(texts))
    return "\n\n".join(slides)


def _xlsx(data: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            if any(v is not None for v in row):
                rows.append(" | ".join("" if v is None else str(v) for v in row))
            if len(rows) >= 500:
                rows.append("... (truncated)")
                break
        out.append(f"--- sheet {ws.title} ---\n" + "\n".join(rows))
    return "\n\n".join(out)
