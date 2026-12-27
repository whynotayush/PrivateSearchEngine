"""XXE-safe XML Sitemap parser for responsible URL discovery."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin

from lxml import etree

_SAFE_XML_PARSER = etree.XMLParser(
    resolve_entities=False,
    no_network=True,
    huge_tree=False,
    recover=True,
)


@dataclass(frozen=True, slots=True)
class SitemapResult:
    """Extracted page URLs and nested sitemap URLs from an XML sitemap."""

    page_urls: tuple[str, ...]
    nested_sitemaps: tuple[str, ...]


def parse_sitemap_xml(xml_text: str, *, max_urls: int = 500, base_url: str = "") -> SitemapResult:
    """Parse <urlset> or <sitemapindex> XML safely without entity expansion or network access."""
    if not xml_text or not xml_text.strip():
        return SitemapResult(page_urls=(), nested_sitemaps=())

    try:
        root = etree.fromstring(xml_text.encode("utf-8", errors="ignore"), parser=_SAFE_XML_PARSER)
    except etree.XMLSyntaxError:
        return SitemapResult(page_urls=(), nested_sitemaps=())

    if root is None:
        return SitemapResult(page_urls=(), nested_sitemaps=())

    page_urls: list[str] = []
    nested_sitemaps: list[str] = []
    seen_pages: set[str] = set()
    seen_nested: set[str] = set()

    def _resolve(raw_url: str) -> str:
        val = raw_url.strip()
        if base_url and val and not val.startswith(("http://", "https://")):
            return urljoin(base_url, val)
        return val

    root_name = etree.QName(root.tag).localname.lower() if isinstance(root.tag, str) else ""
    if root_name == "sitemapindex":
        for loc in root.xpath(".//*[local-name()='sitemap']/*[local-name()='loc']"):
            if isinstance(loc.text, str) and loc.text.strip():
                url = _resolve(loc.text)
                if url.startswith(("http://", "https://")) and url not in seen_nested:
                    seen_nested.add(url)
                    nested_sitemaps.append(url)
                    if len(nested_sitemaps) >= max_urls:
                        break
    elif root_name == "urlset":
        for loc in root.xpath(".//*[local-name()='url']/*[local-name()='loc']"):
            if isinstance(loc.text, str) and loc.text.strip():
                url = _resolve(loc.text)
                if url.startswith(("http://", "https://")) and url not in seen_pages:
                    seen_pages.add(url)
                    page_urls.append(url)
                    if len(page_urls) >= max_urls:
                        break

    return SitemapResult(
        page_urls=tuple(page_urls),
        nested_sitemaps=tuple(nested_sitemaps),
    )
