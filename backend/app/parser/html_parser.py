"""Top-level HTML parser using lxml primary backend with BeautifulSoup html.parser fallback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from bs4 import BeautifulSoup, FeatureNotFound

from app.indexing.language_profiles import detect_language_from_text
from app.parser.content_extractor import HeadingItem, extract_content
from app.parser.deduplication import compute_content_hash, compute_simhash
from app.parser.metadata_extractor import extract_metadata
from app.parser.structured_extractor import (
    extract_html_code_metadata,
    extract_image_metadata,
    extract_structured_entities,
)


@dataclass(frozen=True, slots=True)
class ParsedPage:
    """Complete parsed representation of a fetched HTML document."""

    url: str
    title: str
    meta_description: str
    main_text: str
    headings: tuple[HeadingItem, ...]
    headings_text: str
    canonical_url: str | None
    language: str | None
    author: str | None
    published_at: datetime | None
    links: tuple[str, ...]
    content_hash: str
    simhash: str
    word_count: int
    link_anchors: tuple[tuple[str, str], ...] = ()
    entities: tuple[dict[str, object], ...] = ()
    images: tuple[dict[str, object], ...] = ()
    code_symbols: tuple[str, ...] = ()
    programming_lang: str | None = None


def _build_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except (FeatureNotFound, Exception):
        return BeautifulSoup(html, "html.parser")


def parse_html_document(html: str, *, base_url: str) -> ParsedPage:
    """Parse HTML gracefully (including malformed documents) into structured ParsedPage."""
    soup = _build_soup(html)
    metadata = extract_metadata(soup, base_url=base_url)
    # Extract structured entities, image metadata, and code symbols BEFORE noise removal!
    entities = extract_structured_entities(
        soup,
        base_url=base_url,
        fallback_title=metadata.title,
        fallback_desc=metadata.meta_description,
    )
    images = extract_image_metadata(soup, base_url=base_url)
    prog_lang, code_symbols = extract_html_code_metadata(soup)
    content = extract_content(soup, base_url=base_url)

    # If <title> was empty and body had an H1 extracted, backfill title
    title = metadata.title
    if not title and content.headings:
        title = content.headings[0].text[:1024]

    language = metadata.language
    if not language and content.main_text:
        language = detect_language_from_text(f"{title} {content.main_text}")

    dedup_basis = f"{title}\n{content.main_text}".strip()
    content_hash = compute_content_hash(dedup_basis)
    simhash = compute_simhash(dedup_basis)
    # Count whitespace words plus contiguous CJK character pairs so CJK docs have realistic length
    if content.main_text:
        ws_words = len(content.main_text.split())
        cjk_chars = sum(
            1
            for ch in content.main_text
            if ("\u3040" <= ch <= "\u30ff")
            or ("\u3400" <= ch <= "\u9fff")
            or ("\uac00" <= ch <= "\ud7af")
        )
        word_count = max(ws_words, ws_words + (cjk_chars // 2))
    else:
        word_count = 0

    return ParsedPage(
        url=base_url,
        title=title,
        meta_description=metadata.meta_description,
        main_text=content.main_text,
        headings=content.headings,
        headings_text=content.headings_text,
        canonical_url=metadata.canonical_url,
        language=language,
        author=metadata.author,
        published_at=metadata.published_at,
        links=content.links,
        content_hash=content_hash,
        simhash=simhash,
        word_count=word_count,
        link_anchors=content.link_anchors,
        entities=tuple(entities),
        images=tuple(images),
        code_symbols=code_symbols,
        programming_lang=prog_lang,
    )
