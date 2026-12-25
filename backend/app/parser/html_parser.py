"""Top-level HTML parser using lxml primary backend with BeautifulSoup html.parser fallback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from bs4 import BeautifulSoup, FeatureNotFound

from app.parser.content_extractor import HeadingItem, extract_content
from app.parser.deduplication import compute_content_hash, compute_simhash
from app.parser.metadata_extractor import extract_metadata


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


def _build_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except (FeatureNotFound, Exception):
        return BeautifulSoup(html, "html.parser")


def parse_html_document(html: str, *, base_url: str) -> ParsedPage:
    """Parse HTML gracefully (including malformed documents) into structured ParsedPage."""
    soup = _build_soup(html)
    metadata = extract_metadata(soup, base_url=base_url)
    content = extract_content(soup, base_url=base_url)

    # If <title> was empty and body had an H1 extracted, backfill title
    title = metadata.title
    if not title and content.headings:
        title = content.headings[0].text[:1024]

    dedup_basis = f"{title}\n{content.main_text}".strip()
    content_hash = compute_content_hash(dedup_basis)
    simhash = compute_simhash(dedup_basis)
    word_count = len(content.main_text.split()) if content.main_text else 0

    return ParsedPage(
        url=base_url,
        title=title,
        meta_description=metadata.meta_description,
        main_text=content.main_text,
        headings=content.headings,
        headings_text=content.headings_text,
        canonical_url=metadata.canonical_url,
        language=metadata.language,
        author=metadata.author,
        published_at=metadata.published_at,
        links=content.links,
        content_hash=content_hash,
        simhash=simhash,
        word_count=word_count,
        link_anchors=content.link_anchors,
    )
