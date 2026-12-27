"""Boilerplate stripping, main content extraction, headings, and outgoing link extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

from app.parser.text_cleaner import clean_code_block, clean_inline, clean_text

_NOISE_TAGS = frozenset(
    {
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "iframe",
        "nav",
        "footer",
        "aside",
        "form",
        "button",
        "input",
        "select",
        "textarea",
    }
)
_NOISE_ROLES = frozenset({"navigation", "banner", "contentinfo", "complementary", "dialog"})
_NOISE_PATTERN = re.compile(
    r"(?:^|[-_\s])("
    r"ad-slot|ad-banner|ad-container|ad-unit|advert|advertisement|sponsor|sponsored|"
    r"cookie-banner|cookie-consent|cookie-notice|cookie-modal|sidebar|navbar|site-nav|"
    r"main-nav|breadcrumb|breadcrumbs|site-footer|site-header|social-share|share-buttons|"
    r"popup-modal|promo-banner|newsletter-signup"
    r")(?:$|[-_\s])",
    re.IGNORECASE,
)


_GENERIC_ANCHORS = frozenset(
    {
        "click here",
        "read more",
        "learn more",
        "here",
        "link",
        "more",
        "this page",
        "website",
        "home",
        "next",
        "previous",
        "back",
    }
)


@dataclass(frozen=True, slots=True)
class HeadingItem:
    """Extracted HTML heading with level and cleaned text."""

    level: int
    text: str


@dataclass(frozen=True, slots=True)
class ExtractedContent:
    """Cleaned content and structural elements extracted from HTML body."""

    main_text: str
    headings: tuple[HeadingItem, ...]
    headings_text: str
    links: tuple[str, ...]
    link_anchors: tuple[tuple[str, str], ...] = ()


def resolve_document_base_url(soup: BeautifulSoup, fallback_base_url: str) -> str:
    """Resolve effective document base URL honoring valid HTTP(S) <base href> tags."""
    base_tag = soup.find("base", href=True)
    if base_tag is not None:
        href = base_tag.get("href")
        if isinstance(href, str) and href.strip():
            resolved = urljoin(fallback_base_url, href.strip())
            if resolved.startswith(("http://", "https://")):
                return resolved
    return fallback_base_url


def _is_noise_element(tag: Tag) -> bool:
    if tag.name in _NOISE_TAGS:
        return True
    role = tag.get("role")
    if isinstance(role, str) and role.lower() in _NOISE_ROLES:
        return True
    if tag.get("aria-hidden") == "true" or tag.has_attr("hidden"):
        return True

    # Never prune structural landmarks based on heuristic class/id substrings
    if tag.name in {"html", "body", "main", "article"}:
        return False

    attrs = getattr(tag, "attrs", None) or {}
    classes = attrs.get("class") or []
    class_str = " ".join(classes) if isinstance(classes, list) else str(classes)
    el_id = str(attrs.get("id") or "")
    combined = f"{class_str} {el_id}".strip()
    return bool(combined and _NOISE_PATTERN.search(combined))


def _extract_links(
    soup: BeautifulSoup, effective_base_url: str
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    links: list[str] = []
    seen: set[str] = set()
    anchor_map: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        raw = href.strip()
        if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
            continue
        resolved = urljoin(effective_base_url, raw)
        if not resolved.startswith(("http://", "https://")):
            continue
        if resolved not in seen:
            seen.add(resolved)
            links.append(resolved)
        anchor_txt = clean_inline(anchor.get_text(" ", strip=True))[:160]
        if anchor_txt and anchor_txt.lower() not in _GENERIC_ANCHORS and resolved not in anchor_map:
            anchor_map[resolved] = anchor_txt
    return tuple(links), tuple(anchor_map.items())


def _select_primary_container(soup: BeautifulSoup) -> Tag:
    """Select <main>, [role=main], single <article>, multi-article parent, or density fallback."""
    for selector in (soup.find("main"), soup.find(None, attrs={"role": "main"})):
        if (
            isinstance(selector, Tag)
            and len(clean_inline(selector.get_text(" ", strip=True))) >= 40
        ):
            return selector

    articles = [
        art
        for art in soup.find_all("article")
        if len(clean_inline(art.get_text(" ", strip=True))) >= 40
    ]
    if len(articles) == 1:
        return articles[0]
    if len(articles) > 1:
        parent = articles[0].parent
        if isinstance(parent, Tag) and all(parent in art.parents for art in articles):
            return parent
        return soup.body if isinstance(soup.body, Tag) else soup

    body = soup.body if isinstance(soup.body, Tag) else soup
    best_tag: Tag = body
    best_score = -1.0

    for candidate in body.find_all(["div", "section", "article", "main"], recursive=True):
        paragraphs = candidate.find_all("p")
        p_chars = sum(len(clean_inline(p.get_text(" ", strip=True))) for p in paragraphs)
        total_chars = len(clean_inline(candidate.get_text(" ", strip=True)))
        link_chars = sum(
            len(clean_inline(a.get_text(" ", strip=True))) for a in candidate.find_all("a")
        )
        link_ratio = link_chars / max(1, total_chars)
        score = (p_chars + 0.3 * total_chars) * (1.0 - min(0.85, link_ratio))
        if p_chars >= 60 and score > best_score:
            best_score = score
            best_tag = candidate

    return best_tag


def extract_content(soup: BeautifulSoup, base_url: str) -> ExtractedContent:
    """Strip boilerplate, extract primary text, headings, and outgoing links."""
    effective_base = resolve_document_base_url(soup, base_url)
    # Extract outgoing links and anchor texts before stripping <header>/<nav>
    links, link_anchors = _extract_links(soup, effective_base)

    # Remove noise elements from a copy-safe traversal
    for tag in list(soup.find_all(True)):
        if tag.decomposed or tag.parent is None:
            continue
        if _is_noise_element(tag):
            tag.decompose()

    container = _select_primary_container(soup)

    headings: list[HeadingItem] = []
    for h_tag in container.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        level = int(h_tag.name[1])
        text = clean_inline(h_tag.get_text(" ", strip=True))
        if text:
            headings.append(HeadingItem(level=level, text=text))

    block_tag_names = frozenset(
        {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "td", "th"}
    )
    inline_tag_names = frozenset(
        {
            "a",
            "abbr",
            "b",
            "cite",
            "code",
            "em",
            "i",
            "mark",
            "q",
            "small",
            "span",
            "strong",
            "sub",
            "sup",
            "time",
        }
    )
    block_texts: list[str] = []
    seen_prose_blocks: set[str] = set()

    def _walk_blocks(node: Tag) -> None:
        direct_fragments: list[str] = []

        def _flush_direct() -> None:
            if direct_fragments:
                joined = clean_text(" ".join(direct_fragments))
                direct_fragments.clear()
                if joined and joined not in seen_prose_blocks:
                    seen_prose_blocks.add(joined)
                    block_texts.append(joined)

        children = list(node.children)
        has_sibling_prose = any(
            (isinstance(c, NavigableString) and bool(str(c).strip()))
            or (isinstance(c, Tag) and c.name in inline_tag_names and c.name != "a")
            for c in children
        )

        for child in children:
            if isinstance(child, NavigableString):
                text = str(child).strip()
                if text:
                    direct_fragments.append(text)
                continue
            if not isinstance(child, Tag):
                continue
            if child.name == "a" and not direct_fragments and not has_sibling_prose:
                # Standalone nav-only anchors directly under <main>/<div> with no sibling prose
                # are captured in links rather than polluting main_text.
                continue
            if child.name in inline_tag_names and child.find(list(block_tag_names)) is None:
                inline_txt = clean_inline(child.get_text(" ", strip=True))
                if inline_txt:
                    direct_fragments.append(inline_txt)
                continue
            if child.name == "pre":
                _flush_direct()
                txt = clean_code_block(child.get_text("\n"))
                if txt and txt not in seen_prose_blocks:
                    seen_prose_blocks.add(txt)
                    block_texts.append(txt)
            elif child.name in block_tag_names:
                _flush_direct()
                # If container block encloses inner block elements (e.g. blockquote/p or nested
                # lists), recurse cleanly instead of duplicating nested children.
                has_nested_blocks = child.find(list(block_tag_names)) is not None
                if has_nested_blocks:
                    _walk_blocks(child)
                else:
                    txt = clean_text(child.get_text(" ", strip=True))
                    if not txt:
                        continue
                    if child.name in {"td", "th"}:
                        block_texts.append(txt)
                    elif txt not in seen_prose_blocks:
                        seen_prose_blocks.add(txt)
                        block_texts.append(txt)
            else:
                _flush_direct()
                _walk_blocks(child)
        _flush_direct()

    _walk_blocks(container)
    # Preserve single/multi-line code indentation inside extracted blocks
    main_text = "\n\n".join(block_texts).strip()
    if not main_text:
        main_text = clean_text(container.get_text("\n", strip=True))

    headings_text = " ".join(item.text for item in headings)

    return ExtractedContent(
        main_text=main_text,
        headings=tuple(headings),
        headings_text=headings_text,
        links=links,
        link_anchors=link_anchors,
    )
