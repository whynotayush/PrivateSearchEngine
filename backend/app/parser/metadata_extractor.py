"""Metadata extraction from HTML head tags, OpenGraph, and JSON-LD."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.crawler.url_normalizer import normalize_url
from app.parser.content_extractor import resolve_document_base_url
from app.parser.text_cleaner import clean_inline

_LANG_TOKEN_RE = re.compile(r"^([a-z]{2,3})(?:-[a-z0-9]{2,8})?$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class PageMetadata:
    """Structured metadata extracted from an HTML page."""

    title: str
    meta_description: str
    canonical_url: str | None
    language: str | None
    author: str | None
    published_at: datetime | None


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate:
        return None
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(candidate)
        return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(candidate[:32], fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    try:
        rfc_dt = parsedate_to_datetime(candidate)
        return rfc_dt.astimezone(UTC) if rfc_dt.tzinfo is not None else rfc_dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _iter_json_ld_nodes(data: object) -> list[dict[str, object]]:
    nodes: list[dict[str, object]] = []
    if isinstance(data, list):
        for item in data:
            nodes.extend(_iter_json_ld_nodes(item))
    elif isinstance(data, dict):
        nodes.append(data)
        graph = data.get("@graph")
        if graph is not None:
            nodes.extend(_iter_json_ld_nodes(graph))
    return nodes


def _extract_author_field(raw_author: object) -> str | None:
    if isinstance(raw_author, str):
        return clean_inline(raw_author)[:255] or None
    if isinstance(raw_author, dict):
        name = raw_author.get("name")
        if isinstance(name, str):
            return clean_inline(name)[:255] or None
    if isinstance(raw_author, list):
        for item in raw_author:
            extracted = _extract_author_field(item)
            if extracted:
                return extracted
    return None


def _extract_json_ld(soup: BeautifulSoup) -> tuple[str | None, datetime | None]:
    author: str | None = None
    published: datetime | None = None

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        text = script.string or script.get_text()
        if not text:
            continue
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_json_ld_nodes(data):
            if published is None:
                raw_date = node.get("datePublished") or node.get("dateCreated")
                if isinstance(raw_date, str):
                    published = _parse_datetime(raw_date)
            if author is None:
                author = _extract_author_field(node.get("author"))
            if author is not None and published is not None:
                break
    return author, published


def _meta_content(soup: BeautifulSoup, *names: tuple[str, str]) -> str:
    for attr_name, attr_value in names:
        tag = soup.find("meta", attrs={attr_name: re.compile(f"^{re.escape(attr_value)}$", re.I)})
        if tag is not None:
            content = tag.get("content")
            if isinstance(content, str) and content.strip():
                return clean_inline(content)
    return ""


def _normalize_language(raw_lang: str | None) -> str | None:
    if not raw_lang:
        return None
    cleaned = clean_inline(raw_lang).replace("_", "-").lower()
    match = _LANG_TOKEN_RE.match(cleaned)
    if match:
        return match.group(1)
    return cleaned[:16] if cleaned else None


def extract_metadata(soup: BeautifulSoup, base_url: str) -> PageMetadata:
    """Extract title, description, canonical URL, language, author, and publish timestamp."""
    effective_base = resolve_document_base_url(soup, base_url)
    title = ""
    if soup.title is not None:
        title = clean_inline(soup.title.get_text(" ", strip=True))
    if not title:
        title = _meta_content(soup, ("property", "og:title"), ("name", "twitter:title"))
    if not title:
        for h1 in soup.find_all("h1"):
            if h1.find_parent(["nav", "header", "footer", "aside"]) is None:
                title = clean_inline(h1.get_text(" ", strip=True))
                if title:
                    break
        if not title:
            h1_any = soup.find("h1")
            if h1_any is not None:
                title = clean_inline(h1_any.get_text(" ", strip=True))
    title = title[:1024]

    meta_description = _meta_content(
        soup,
        ("name", "description"),
        ("property", "og:description"),
        ("name", "twitter:description"),
    )

    canonical_url: str | None = None
    canonical_tag = soup.find(
        "link",
        rel=lambda r: (
            r is not None
            and "canonical" in [x.lower() for x in (r if isinstance(r, list) else [r])]
        ),
    )
    if canonical_tag is not None:
        href = canonical_tag.get("href")
        if isinstance(href, str) and href.strip():
            resolved = urljoin(effective_base, href.strip())
            if resolved.startswith(("http://", "https://")):
                try:
                    canonical_url = normalize_url(resolved)[:2048]
                except ValueError:
                    canonical_url = resolved[:2048]

    html_tag = soup.find("html")
    raw_lang: str | None = None
    if html_tag is not None and isinstance(html_tag.get("lang"), str):
        raw_lang = str(html_tag.get("lang"))
    if not raw_lang:
        raw_lang = (
            _meta_content(
                soup,
                ("http-equiv", "content-language"),
                ("property", "og:locale"),
            )
            or None
        )
    language = _normalize_language(raw_lang)

    json_ld_author, json_ld_published = _extract_json_ld(soup)
    author = (
        _meta_content(soup, ("name", "author"), ("property", "article:author"))[:255]
        or json_ld_author
        or None
    )

    published_raw = _meta_content(
        soup,
        ("property", "article:published_time"),
        ("name", "pubdate"),
        ("name", "publish-date"),
        ("name", "date"),
        ("name", "DC.date.issued"),
    )
    published_at = _parse_datetime(published_raw) or json_ld_published
    if published_at is None:
        time_tag = soup.find("time", attrs={"datetime": True})
        if time_tag is not None and isinstance(time_tag.get("datetime"), str):
            published_at = _parse_datetime(str(time_tag.get("datetime")))

    return PageMetadata(
        title=title,
        meta_description=meta_description,
        canonical_url=canonical_url,
        language=language,
        author=author,
        published_at=published_at,
    )
