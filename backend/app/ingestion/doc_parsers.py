"""Safe local document & code parsing (TXT, MD, HTML, PDF, DOCX, source files) with guards."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from html import escape
from pathlib import Path

from app.parser.html_parser import ParsedPage, parse_html_document
from app.parser.structured_extractor import extract_code_symbols
from app.parser.text_cleaner import clean_code_block, clean_text

_CODE_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".sql": "sql",
    ".sh": "bash",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
}
SUPPORTED_EXTENSIONS = frozenset(
    {".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx", *_CODE_EXTENSIONS.keys()}
)
MAX_PDF_PAGES = 200
MAX_EXTRACTED_CHARS = 1_000_000
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_DOCX_ENTRIES = 1000
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
_MD_FENCE_OPEN_RE = re.compile(r"^(`{3,}|~{3,})([a-zA-Z0-9_+#.-]*)\s*$")


class DocumentIngestionError(ValueError):
    """Raised when an uploaded or local document fails safety or format validation."""


@dataclass(frozen=True, slots=True)
class IngestedDocumentData:
    """Normalized extracted content ready for DocumentIndexer."""

    parsed_page: ParsedPage
    file_type: str
    programming_lang: str | None = None
    doc_type: str = "document"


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
    """Validate entry count, paths, and actual streamed uncompressed size."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise DocumentIngestionError("DOCX archive contains too many entries.")
            total_uncompressed = 0
            for info in infos:
                if info.filename.startswith("/") or ".." in Path(info.filename).parts:
                    raise DocumentIngestionError("DOCX archive contains unsafe entry path.")
                if info.file_size and info.file_size > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise DocumentIngestionError("DOCX archive exceeds uncompressed size limit.")
                with zf.open(info, "r") as stream:
                    while True:
                        chunk = stream.read(65_536)
                        if not chunk:
                            break
                        total_uncompressed += len(chunk)
                        if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                            raise DocumentIngestionError(
                                "DOCX archive exceeds uncompressed size limit."
                            )
    except zipfile.BadZipFile as exc:
        raise DocumentIngestionError("Malformed DOCX archive.") from exc


def _extract_pdf_text(data: bytes) -> tuple[str, str, str | None, datetime | None]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentIngestionError(
            "Optional dependency 'pypdf' is required for PDF files."
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentIngestionError("Encrypted PDFs are not supported.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentIngestionError(f"PDF exceeds max page limit ({MAX_PDF_PAGES}).")
        title = ""
        author: str | None = None
        published: datetime | None = None
        if reader.metadata:
            if reader.metadata.title:
                title = clean_text(str(reader.metadata.title))[:512]
            if getattr(reader.metadata, "author", None):
                author = clean_text(str(reader.metadata.author))[:255] or None
            created = getattr(reader.metadata, "creation_date", None)
            if isinstance(created, datetime):
                published = (
                    created.astimezone(UTC)
                    if created.tzinfo is not None
                    else created.replace(tzinfo=UTC)
                )
        chunks: list[str] = []
        total_chars = 0
        for page in reader.pages:
            txt = page.extract_text() or ""
            total_chars += len(txt)
            if total_chars > MAX_EXTRACTED_CHARS:
                raise DocumentIngestionError("PDF extracted text exceeds safety limit.")
            chunks.append(txt)
        return title, clean_text("\n\n".join(chunks)), author, published
    except DocumentIngestionError:
        raise
    except Exception as exc:
        raise DocumentIngestionError(f"Unable to parse PDF: {type(exc).__name__}") from exc


def _extract_docx_text(
    data: bytes,
) -> tuple[str, str, list[tuple[int, str]], str | None, datetime | None]:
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
        author: str | None = None
        published: datetime | None = None
        if doc.core_properties:
            if doc.core_properties.title:
                title = clean_text(str(doc.core_properties.title))[:512]
            if doc.core_properties.author:
                author = clean_text(str(doc.core_properties.author))[:255] or None
            created = doc.core_properties.created or doc.core_properties.modified
            if isinstance(created, datetime):
                published = (
                    created.astimezone(UTC)
                    if created.tzinfo is not None
                    else created.replace(tzinfo=UTC)
                )
        total_chars = 0
        for para in doc.paragraphs:
            text = clean_text(para.text)
            if not text:
                continue
            total_chars += len(text)
            if total_chars > MAX_EXTRACTED_CHARS:
                raise DocumentIngestionError("DOCX extracted text exceeds safety limit.")
            paragraphs.append(text)
            style_name = (para.style.name if para.style else "") or ""
            if style_name.lower().startswith("heading"):
                digits = "".join(ch for ch in style_name if ch.isdigit())
                level = min(6, max(1, int(digits))) if digits else 1
                headings.append((level, text[:256]))
                if not title:
                    title = text[:256]
        for table in doc.tables:
            for row in table.rows:
                row_text = clean_text(" | ".join(cell.text for cell in row.cells if cell.text))
                if row_text:
                    total_chars += len(row_text)
                    if total_chars > MAX_EXTRACTED_CHARS:
                        raise DocumentIngestionError("DOCX extracted text exceeds safety limit.")
                    paragraphs.append(row_text)
        return title, "\n\n".join(paragraphs), headings, author, published
    except DocumentIngestionError:
        raise
    except Exception as exc:
        raise DocumentIngestionError(f"Unable to parse DOCX: {type(exc).__name__}") from exc


def _parse_markdown(
    decoded: str, *, fallback_title: str
) -> tuple[str, list[tuple[int, str]], str, str | None, tuple[str, ...]]:
    """Parse Markdown cleanly: ignore # comments inside code fences and preserve indentation."""
    headings: list[tuple[int, str]] = []
    prose_lines: list[str] = []
    code_chunks: list[str] = []
    fence_langs: list[str] = []
    blocks: list[tuple[str, str, str]] = []  # (kind, lang, text)

    in_fence = False
    fence_marker = ""
    current_lang = ""
    buf: list[str] = []

    for raw_line in decoded.splitlines():
        if not in_fence:
            open_match = _MD_FENCE_OPEN_RE.match(raw_line)
            if open_match:
                if prose_lines:
                    blocks.append(("prose", "", "\n".join(prose_lines)))
                    prose_lines.clear()
                in_fence = True
                fence_marker = open_match.group(1)
                current_lang = open_match.group(2).lower()[:32]
                if current_lang and current_lang not in fence_langs:
                    fence_langs.append(current_lang)
                buf = []
                continue
            heading_match = _MD_HEADING_RE.match(raw_line.strip())
            if heading_match:
                htxt = clean_text(heading_match.group(2))[:256]
                if htxt:
                    headings.append((len(heading_match.group(1)), htxt))
                continue
            prose_lines.append(raw_line)
        else:
            if raw_line.strip().startswith(fence_marker):
                code_body = clean_code_block("\n".join(buf))
                if code_body:
                    code_chunks.append(code_body)
                    blocks.append(("code", current_lang, code_body))
                in_fence = False
                fence_marker = ""
                current_lang = ""
                buf = []
            else:
                buf.append(raw_line)

    if in_fence and buf:
        code_body = clean_code_block("\n".join(buf))
        if code_body:
            code_chunks.append(code_body)
            blocks.append(("code", current_lang, code_body))
    if prose_lines:
        blocks.append(("prose", "", "\n".join(prose_lines)))

    title = headings[0][1] if headings else fallback_title
    body_parts: list[str] = []
    for kind, lang, content in blocks:
        if kind == "code":
            lang_cls = f' class="language-{escape(lang)}"' if lang else ""
            body_parts.append(f"<pre><code{lang_cls}>{escape(content)}</code></pre>")
        else:
            cleaned = clean_text(content)
            for para in cleaned.split("\n\n"):
                if para.strip():
                    body_parts.append(f"<p>{escape(para)}</p>")

    h_tags = "".join(f"<h{lvl}>{escape(txt)}</h{lvl}>" for lvl, txt in headings[:40])
    html_wrap = (
        f"<!doctype html><html><head><title>{escape(title[:512])}</title></head>"
        f"<body><main>{h_tags}{''.join(body_parts)}</main></body></html>"
    )
    symbols = tuple(extract_code_symbols("\n".join(code_chunks))) if code_chunks else ()
    return title, headings, html_wrap, (fence_langs[0] if fence_langs else None), symbols


def parse_local_document(
    *,
    filename: str,
    data: bytes,
    source_url: str,
    max_bytes: int = 10_485_760,
) -> IngestedDocumentData:
    """Parse supported local document/code bytes safely without executing embedded content."""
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

    if ext in {".html", ".htm"}:
        html_text = data.decode("utf-8", errors="replace")
        parsed = parse_html_document(html_text, base_url=source_url)
        return IngestedDocumentData(
            parsed_page=parsed,
            file_type="html",
            programming_lang=parsed.programming_lang,
        )

    if ext in _CODE_EXTENSIONS:
        decoded = clean_code_block(data.decode("utf-8", errors="replace"))[:MAX_EXTRACTED_CHARS]
        lang = _CODE_EXTENSIONS[ext]
        symbols = tuple(extract_code_symbols(decoded))
        html_wrap = (
            f"<!doctype html><html><head><title>{escape(safe_name[:512])}</title></head>"
            f'<body><main><pre><code class="language-{escape(lang)}">'
            f"{escape(decoded)}</code></pre></main></body></html>"
        )
        parsed = parse_html_document(html_wrap, base_url=source_url)
        parsed = replace(parsed, code_symbols=symbols, programming_lang=lang)
        return IngestedDocumentData(
            parsed_page=parsed,
            file_type=ext.lstrip("."),
            programming_lang=lang,
            doc_type="code",
        )

    if ext in {".md", ".markdown"}:
        decoded = data.decode("utf-8", errors="replace")[:MAX_EXTRACTED_CHARS]
        _title, _headings, html_wrap, prog_lang, symbols = _parse_markdown(
            decoded, fallback_title=safe_name
        )
        parsed = parse_html_document(html_wrap, base_url=source_url)
        if symbols or prog_lang:
            parsed = replace(
                parsed,
                code_symbols=symbols or parsed.code_symbols,
                programming_lang=prog_lang or parsed.programming_lang,
            )
        return IngestedDocumentData(
            parsed_page=parsed,
            file_type="md",
            programming_lang=prog_lang,
            doc_type="docs" if prog_lang else "document",
        )

    if ext == ".txt":
        decoded = clean_text(data.decode("utf-8", errors="replace")[:MAX_EXTRACTED_CHARS])
        html_wrap = _wrap_plain_as_html(title=safe_name, body=decoded, headings=[])
        parsed = parse_html_document(html_wrap, base_url=source_url)
        return IngestedDocumentData(parsed_page=parsed, file_type="txt")

    if ext == ".pdf":
        title, body, author, published = _extract_pdf_text(data)
        html_wrap = _wrap_plain_as_html(title=title or safe_name, body=body, headings=[])
        parsed = parse_html_document(html_wrap, base_url=source_url)
        if author or published:
            parsed = replace(
                parsed,
                author=author or parsed.author,
                published_at=published or parsed.published_at,
            )
        return IngestedDocumentData(parsed_page=parsed, file_type="pdf")

    title, body, headings, author, published = _extract_docx_text(data)
    html_wrap = _wrap_plain_as_html(title=title or safe_name, body=body, headings=headings)
    parsed = parse_html_document(html_wrap, base_url=source_url)
    if author or published:
        parsed = replace(
            parsed,
            author=author or parsed.author,
            published_at=published or parsed.published_at,
        )
    return IngestedDocumentData(parsed_page=parsed, file_type="docx")


def _wrap_plain_as_html(*, title: str, body: str, headings: list[tuple[int, str]]) -> str:
    h_tags = "".join(f"<h{lvl}>{escape(txt)}</h{lvl}>" for lvl, txt in headings[:40])
    paras = "".join(f"<p>{escape(p)}</p>" for p in body.split("\n\n") if p.strip())
    return (
        f"<!doctype html><html><head><title>{escape(title[:512])}</title></head>"
        f"<body><main>{h_tags}{paras}</main></body></html>"
    )
