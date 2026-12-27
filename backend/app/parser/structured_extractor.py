"""Structured entity (JSON-LD/OG/Microdata), image metadata, and code symbol extraction."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import Tag

from app.parser.text_cleaner import clean_inline

_SUPPORTED_ENTITY_TYPES = frozenset(
    {
        "Organization",
        "Person",
        "SoftwareApplication",
        "SoftwareSourceCode",
        "Article",
        "NewsArticle",
        "TechArticle",
        "BlogPosting",
        "Product",
        "Book",
        "DefinedTerm",
        "WebSite",
        "Event",
        "Place",
        "Course",
    }
)
_CODE_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?"
    r"(?:def|class|fn|func|function|interface|struct|enum|type|trait)\s+"
    r"([A-Za-z_][A-Za-z0-9_]{1,63})\b",
    re.MULTILINE,
)
_LANG_CLASS_RE = re.compile(r"\b(?:language|lang)-([a-zA-Z0-9_+#.-]{1,24})\b")
_MAX_ENTITIES = 6
_MAX_IMAGES = 12
_MAX_SYMBOLS = 64


def _safe_http_url(raw: str | None, base_url: str) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    candidate = raw.strip()
    if not candidate or candidate.startswith(("data:", "javascript:", "vbscript:")):
        return None
    resolved = urljoin(base_url, candidate)
    parsed = urlparse(resolved)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return resolved[:2048]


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


def _stringify_fact(value: object) -> str | None:
    if isinstance(value, str):
        cleaned = clean_inline(value)[:200]
        return cleaned or None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("name", "title", "value", "price"):
            if key in value and isinstance(value[key], (str, int, float)):
                return clean_inline(str(value[key]))[:200]
    return None


def _extract_same_as(raw: object) -> list[str]:
    items: list[str] = []
    if isinstance(raw, str):
        raw_list: list[object] = [raw]
    elif isinstance(raw, list):
        raw_list = raw[:6]
    else:
        return []
    for entry in raw_list:
        if isinstance(entry, str):
            parsed = urlparse(entry.strip())
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                items.append(entry.strip()[:512])
    return items


def extract_structured_entities(
    soup: BeautifulSoup, *, base_url: str, fallback_title: str = "", fallback_desc: str = ""
) -> list[dict[str, Any]]:
    """Extract schema.org JSON-LD, Microdata, and OpenGraph entities (run BEFORE tag removal)."""
    entities: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    domain = urlparse(base_url).netloc.lower()

    # 1. JSON-LD
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_text = script.string or script.get_text()
        if not raw_text:
            continue
        try:
            data = json.loads(raw_text)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_json_ld_nodes(data):
            raw_type = node.get("@type")
            types = raw_type if isinstance(raw_type, list) else [raw_type]
            entity_type = next(
                (str(t) for t in types if isinstance(t, str) and t in _SUPPORTED_ENTITY_TYPES),
                None,
            )
            if entity_type is None:
                continue
            name = _stringify_fact(node.get("name") or node.get("headline"))
            if not name:
                continue
            dedup_key = (entity_type.lower(), name.lower())
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            facts: list[dict[str, str]] = []
            for label, field_key in (
                ("Author", "author"),
                ("Publisher", "publisher"),
                ("Version", "softwareVersion"),
                ("Language", "programmingLanguage"),
                ("License", "license"),
                ("Published", "datePublished"),
                ("Updated", "dateModified"),
                ("Category", "applicationCategory"),
                ("Operating System", "operatingSystem"),
                ("Founding Date", "foundingDate"),
                ("ISBN", "isbn"),
            ):
                val = _stringify_fact(node.get(field_key))
                if val:
                    facts.append({"label": label, "value": val})
            image_raw = node.get("image")
            image_url: str | None = None
            if isinstance(image_raw, str):
                image_url = _safe_http_url(image_raw, base_url)
            elif isinstance(image_raw, dict) and isinstance(image_raw.get("url"), str):
                image_url = _safe_http_url(str(image_raw["url"]), base_url)
            elif isinstance(image_raw, list) and image_raw and isinstance(image_raw[0], str):
                image_url = _safe_http_url(image_raw[0], base_url)
            entities.append(
                {
                    "entity_type": entity_type,
                    "name": name[:256],
                    "description": (_stringify_fact(node.get("description")) or fallback_desc)[
                        :512
                    ],
                    "source_url": base_url,
                    "source_domain": domain,
                    "source_format": "json-ld",
                    "facts": facts[:10],
                    "same_as": _extract_same_as(node.get("sameAs")),
                    "image_url": image_url,
                }
            )
            if len(entities) >= _MAX_ENTITIES:
                return entities

    # 2. Microdata (itemscope + itemtype + itemprop)
    for mnode in soup.find_all(True, attrs={"itemscope": True, "itemtype": True}):
        if not isinstance(mnode, Tag):
            continue
        itemtype = str(mnode.get("itemtype") or "")
        raw_t = itemtype.rstrip("/").rsplit("/", 1)[-1]
        if raw_t not in _SUPPORTED_ENTITY_TYPES:
            continue
        props: dict[str, str] = {}
        for prop_tag in mnode.find_all(True, attrs={"itemprop": True}):
            if not isinstance(prop_tag, Tag):
                continue
            prop_name = str(prop_tag.get("itemprop") or "").strip()
            if not prop_name or prop_name in props:
                continue
            val = (
                str(prop_tag.get("content") or "")
                or str(prop_tag.get("datetime") or "")
                or clean_inline(prop_tag.get_text(" ", strip=True))
            )
            if val:
                props[prop_name] = val[:256]
        name = props.get("name") or props.get("headline")
        if not name:
            continue
        dedup_key = (raw_t.lower(), name.lower())
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        facts = [
            {"label": label, "value": props[key]}
            for label, key in (
                ("Author", "author"),
                ("Publisher", "publisher"),
                ("Version", "softwareVersion"),
                ("Language", "programmingLanguage"),
                ("Published", "datePublished"),
            )
            if key in props
        ]
        entities.append(
            {
                "entity_type": raw_t,
                "name": name,
                "description": (props.get("description") or fallback_desc)[:512],
                "source_url": base_url,
                "source_domain": domain,
                "source_format": "schema.org",
                "facts": facts[:8],
                "same_as": [],
                "image_url": _safe_http_url(props.get("image"), base_url),
            }
        )
        if len(entities) >= _MAX_ENTITIES:
            return entities

    # 3. OpenGraph fallback card if page declares og:title + og:type
    if not entities:
        og_type_tag = soup.find("meta", attrs={"property": re.compile(r"^og:type$", re.I)})
        og_title_tag = soup.find("meta", attrs={"property": re.compile(r"^og:title$", re.I)})
        og_desc_tag = soup.find("meta", attrs={"property": re.compile(r"^og:description$", re.I)})
        og_site_tag = soup.find("meta", attrs={"property": re.compile(r"^og:site_name$", re.I)})
        og_img_tag = soup.find("meta", attrs={"property": re.compile(r"^og:image$", re.I)})
        og_title = (
            clean_inline(str(og_title_tag.get("content") or "")) if og_title_tag else fallback_title
        )
        if og_type_tag and og_title:
            og_type = clean_inline(str(og_type_tag.get("content") or "WebSite")).title()
            facts = []
            if og_site_tag and og_site_tag.get("content"):
                facts.append(
                    {"label": "Site", "value": clean_inline(str(og_site_tag["content"]))[:128]}
                )
            entities.append(
                {
                    "entity_type": og_type[:64],
                    "name": og_title[:256],
                    "description": (
                        clean_inline(str(og_desc_tag.get("content") or ""))
                        if og_desc_tag
                        else fallback_desc
                    )[:512],
                    "source_url": base_url,
                    "source_domain": domain,
                    "source_format": "opengraph",
                    "facts": facts,
                    "same_as": [],
                    "image_url": (
                        _safe_http_url(str(og_img_tag.get("content") or ""), base_url)
                        if og_img_tag
                        else None
                    ),
                }
            )
    return entities


def extract_image_metadata(soup: BeautifulSoup, *, base_url: str) -> list[dict[str, Any]]:
    """Extract privacy-safe image metadata (alt text, dimensions, license) without fetching."""
    domain = urlparse(base_url).netloc.lower()
    page_license: str | None = None
    lic_tag = soup.find(
        "link",
        rel=lambda r: (
            r is not None and "license" in [x.lower() for x in (r if isinstance(r, list) else [r])]
        ),
    )
    if lic_tag is not None and isinstance(lic_tag.get("href"), str):
        page_license = str(lic_tag["href"])[:256]

    images: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(
        src: str | None,
        *,
        alt: str = "",
        width: object = None,
        height: object = None,
        mime: str | None = None,
        license_val: str | None = None,
    ) -> None:
        if len(images) >= _MAX_IMAGES:
            return
        safe_url = _safe_http_url(src, base_url)
        if not safe_url or safe_url in seen_urls:
            return
        seen_urls.add(safe_url)
        w_int = int(str(width)) if str(width).isdigit() else None
        h_int = int(str(height)) if str(height).isdigit() else None
        images.append(
            {
                "image_url": safe_url,
                "alt_text": clean_inline(alt)[:512],
                "mime_type": mime[:64] if mime else None,
                "width": w_int if (w_int is not None and 0 < w_int <= 20000) else None,
                "height": h_int if (h_int is not None and 0 < h_int <= 20000) else None,
                "license": (license_val or page_license or None),
                "source_page_url": base_url,
                "source_domain": domain,
            }
        )

    for img in soup.find_all("img"):
        if not isinstance(img, Tag):
            continue
        alt_text = str(img.get("alt") or "")
        fig = img.find_parent("figure")
        if fig is not None and not alt_text:
            cap = fig.find("figcaption")
            if cap is not None:
                alt_text = cap.get_text(" ", strip=True)
        src = img.get("src") or img.get("data-src")
        mime_hint: str | None = None
        pic = img.find_parent("picture")
        if pic is not None:
            source_tag = pic.find("source")
            if source_tag is not None and isinstance(source_tag.get("type"), str):
                mime_hint = str(source_tag["type"])
        _add(
            str(src) if isinstance(src, str) else None,
            alt=alt_text,
            width=img.get("width"),
            height=img.get("height"),
            mime=mime_hint,
        )

    og_img = soup.find("meta", attrs={"property": re.compile(r"^og:image$", re.I)})
    if og_img is not None and isinstance(og_img.get("content"), str):
        og_alt = soup.find("meta", attrs={"property": re.compile(r"^og:image:alt$", re.I)})
        og_w = soup.find("meta", attrs={"property": re.compile(r"^og:image:width$", re.I)})
        og_h = soup.find("meta", attrs={"property": re.compile(r"^og:image:height$", re.I)})
        og_mime = soup.find("meta", attrs={"property": re.compile(r"^og:image:type$", re.I)})
        _add(
            str(og_img["content"]),
            alt=str(og_alt.get("content") or "") if og_alt else "",
            width=og_w.get("content") if og_w else None,
            height=og_h.get("content") if og_h else None,
            mime=str(og_mime.get("content") or "") if og_mime else None,
        )
    return images


def extract_code_symbols(text: str) -> list[str]:
    """AST-free, zero-execution lexical symbol extraction for technical documentation & code."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for match in _CODE_SYMBOL_RE.finditer(text):
        sym = match.group(1)
        if sym not in seen_set:
            seen_set.add(sym)
            seen.append(sym)
            if len(seen) >= _MAX_SYMBOLS:
                break
    return seen


def extract_html_code_metadata(soup: BeautifulSoup) -> tuple[str | None, tuple[str, ...]]:
    """Detect primary programming language and symbols from HTML <pre>/<code> blocks."""
    detected_lang: str | None = None
    chunks: list[str] = []
    for block in soup.find_all(["pre", "code"]):
        if not isinstance(block, Tag):
            continue
        if block.name == "code" and block.parent is not None and block.parent.name == "pre":
            classes = " ".join(str(c) for c in (block.get("class") or []))
            m = _LANG_CLASS_RE.search(classes)
            if m and detected_lang is None:
                detected_lang = m.group(1).lower()
            continue
        classes = " ".join(str(c) for c in (block.get("class") or []))
        m = _LANG_CLASS_RE.search(classes)
        if m and detected_lang is None:
            detected_lang = m.group(1).lower()
        if block.name == "pre":
            chunks.append(block.get_text("\n"))
    if not chunks:
        return detected_lang, ()
    symbols = extract_code_symbols("\n".join(chunks))
    return detected_lang, tuple(symbols)
