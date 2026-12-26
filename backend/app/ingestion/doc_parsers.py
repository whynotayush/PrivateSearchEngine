"""Safe local document parsing (TXT, MD, HTML, PDF, DOCX) with ZIP-bomb and path guards."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.parser.html_parser import ParsedPage, parse_html_document
from app.parser.text_cleaner import clean_text

SUPPORTED_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx"})
MAX_PDF_PAGES = 200
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_DOCX_ENTRIES = 1000
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_MD_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+#.-]*)\n", re.MULTILINE)


class DocumentIngestionError(ValueError):
    """Raised when an uploaded or local document fails safety or format validation."""


@dataclass(frozen=True, slots=True)
class IngestedDocumentData:
    """Normalized extracted content ready for DocumentIndexer."""

    parsed_page: ParsedPage
    file_type: str
    programming_lang: str | None = None


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_resolve_within_roots(candidate: Path, allowed_roots: list[str]) -> Path:
    """Ensure candidate file resides strictly inside an explicitly configured root directory."""
    if not allowed_roots:
        raise DocumentIngestionError(
            "Local directory ingestion is disabled (PSE_LOCAL_INGEST_DIRS empty)."
        )
    resolved = candidate.expanduser().resolve(strict=True)
    if not resolved.is_file():
        raise DocumentIngestionError("Target path is not a regular file.")
    for root_raw in allowed_roots:
        root_path = Path(root_raw).expanduser().resolve()
        if resolved.is_relative_to(root_path):
            return resolved
    raise DocumentIngestionError("Path escapes configured PSE_LOCAL_INGEST_DIRS boundaries.")


def _validate_docx_zip_safety(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise DocumentIngestionError("DOCX archive contains too many entries.")
            total_uncompressed = 0
            for info in infos:
                if info.filename.startswith("/") or ".." in Path(info.filename).parts:
                    raise DocumentIngestionError("DOCX archive contains unsafe entry path.")
                total_uncompressed += int(info.file_size or 0)
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise DocumentIngestionError("DOCX archive exceeds uncompressed size limit.")
    except zipfile.BadZipFile as exc:
        raise DocumentIngestionError("Malformed DOCX archive.") from exc


def _extract_pdf_text(data: bytes) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentIngestionError(
            "Optional dependency 'pypdf' is required for PDF files."
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentIngestionError(f"PDF exceeds max page limit ({MAX_PDF_PAGES}).")
        title = ""
        if reader.metadata and reader.metadata.title:
            title = clean_text(str(reader.metadata.title))[:512]
        chunks = []
        for page in reader.pages:
            chunks.append(page.extract_text() or "")
        return title, clean_text("\n\n".join(chunks))
    except DocumentIngestionError:
        raise
    except Exception as exc:
        raise DocumentIngestionError(f"Unable to parse PDF: {type(exc).__name__}") from exc


def _extract_docx_text(data: bytes) -> tuple[str, str, list[tuple[int, str]]]:
    _validate_docx_zip_safety(data)
    try:
        from docx import Document as DocxDocument
    except ImportError as exc:
        raise DocumentIngestionError(
            "Optional dependency 'python-docx' is required for DOCX files."
        ) from exc
    try:
        doc = DocxDocument(io.BytesIO(data))
        paragraphs: list[str] = []
        headings: list[tuple[int, str]] = []
        title = ""
        if doc.core_properties and doc.core_properties.title:
            title = clean_text(str(doc.core_properties.title))[:512]
        for para in doc.paragraphs:
            text = clean_text(para.text)
            if not text:
                continue
            paragraphs.append(text)
            style_name = (para.style.name if para.style else "") or ""
            if style_name.lower().startswith("heading"):
                digits = "".join(ch for ch in style_name if ch.isdigit())
                level = min(6, max(1, int(digits))) if digits else 1
                headings.append((level, text[:256]))
                if not title:
                    title = text[:256]
        return title, "\n\n".join(paragraphs), headings
    except DocumentIngestionError:
        raise
    except Exception as exc:
        raise DocumentIngestionError(f"Unable to parse DOCX: {type(exc).__name__}") from exc


def parse_local_document(
    *,
    filename: str,
    data: bytes,
    source_url: str,
    max_bytes: int = 10_485_760,
) -> IngestedDocumentData:
    """Parse supported local document bytes safely without executing embedded scripts."""
    if len(data) == 0:
        raise DocumentIngestionError("Uploaded document is empty.")
    if len(data) > max_bytes:
        raise DocumentIngestionError(f"Document exceeds maximum upload size ({max_bytes} bytes).")

    safe_name = Path(filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise DocumentIngestionError(
            f"Unsupported file type '{ext}'. Allowed: {sorted(SUPPORTED_EXTENSIONS)}"
        )

    prog_lang: str | None = None
    if ext in {".html", ".htm"}:
        html_text = data.decode("utf-8", errors="replace")
        parsed = parse_html_document(html_text, base_url=source_url)
        return IngestedDocumentData(parsed_page=parsed, file_type="html")

    if ext in {".txt", ".md", ".markdown"}:
        decoded = data.decode("utf-8", errors="replace")
        title = safe_name
        headings: list[tuple[int, str]] = []
        if ext in {".md", ".markdown"}:
            for match in _MD_HEADING_RE.finditer(decoded):
                level = len(match.group(1))
                htxt = clean_text(match.group(2))[:256]
                if htxt:
                    headings.append((level, htxt))
            if headings:
                title = headings[0][1]
            fence = _MD_CODE_FENCE_RE.search(decoded)
            if fence and fence.group(1):
                prog_lang = fence.group(1).lower()[:32]
        cleaned = clean_text(decoded)
        html_wrap = _wrap_plain_as_html(title=title, body=cleaned, headings=headings)
        parsed = parse_html_document(html_wrap, base_url=source_url)
        return IngestedDocumentData(
            parsed_page=parsed,
            file_type="md" if ext in {".md", ".markdown"} else "txt",
            programming_lang=prog_lang,
        )

    if ext == ".pdf":
        title, body = _extract_pdf_text(data)
        html_wrap = _wrap_plain_as_html(title=title or safe_name, body=body, headings=[])
        parsed = parse_html_document(html_wrap, base_url=source_url)
        return IngestedDocumentData(parsed_page=parsed, file_type="pdf")

    title, body, headings = _extract_docx_text(data)
    html_wrap = _wrap_plain_as_html(title=title or safe_name, body=body, headings=headings)
    parsed = parse_html_document(html_wrap, base_url=source_url)
    return IngestedDocumentData(parsed_page=parsed, file_type="docx")


def _wrap_plain_as_html(*, title: str, body: str, headings: list[tuple[int, str]]) -> str:
    from html import escape

    h_tags = "".join(f"<h{lvl}>{escape(txt)}</h{lvl}>" for lvl, txt in headings[:40])
    paras = "".join(f"<p>{escape(p)}</p>" for p in body.split("\n\n") if p.strip())
    return (
        f"<!doctype html><html><head><title>{escape(title[:512])}</title></head>"
        f"<body><main>{h_tags}{paras}</main></body></html>"
    )
