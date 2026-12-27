"""XXE-safe RSS/Atom feed discovery and URL extraction."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from lxml import etree

_SAFE_XML_PARSER = etree.XMLParser(
    resolve_entities=False,
    no_network=True,
    huge_tree=False,
    recover=True,
)
_FEED_MIME_TYPES = frozenset(
    {
        "application/rss+xml",
        "application/atom+xml",
        "application/xml",
        "text/xml",
    }
)


@dataclass(frozen=True, slots=True)
class FeedResult:
    """Extracted entry URLs from an RSS or Atom syndication feed."""

    feed_type: str  # rss | atom | unknown
    entry_urls: tuple[str, ...]


def discover_feed_urls(html: str, *, base_url: str, max_feeds: int = 5) -> list[str]:
    """Extract safe HTTP(S) alternate RSS/Atom feed links from an HTML document head."""
    if not html or "alternate" not in html.lower():
        return []
    soup = BeautifulSoup(html, "lxml")
    found: list[str] = []
    seen: set[str] = set()
    for link in soup.find_all("link"):
        raw_rels: object = link.get("rel")
        rel_tokens = (
            {str(r).lower() for r in raw_rels}
            if isinstance(raw_rels, list)
            else ({str(raw_rels).lower()} if raw_rels is not None else set())
        )
        if "alternate" not in rel_tokens:
            continue
        raw_type = str(link.get("type") or "").split(";", 1)[0].strip().lower()
        if raw_type not in {"application/rss+xml", "application/atom+xml"}:
            continue
        href = str(link.get("href") or "").strip()
        if not href:
            continue
        resolved = urljoin(base_url, href)
        if resolved.startswith(("http://", "https://")) and resolved not in seen:
            seen.add(resolved)
            found.append(resolved)
            if len(found) >= max_feeds:
                break
    return found


def is_supported_feed_mime(mime: str) -> bool:
    """Return True when MIME type is acceptable for RSS/Atom feed XML."""
    clean = mime.split(";", 1)[0].strip().lower()
    return not clean or clean in _FEED_MIME_TYPES or clean.startswith("text/plain")


def parse_feed_xml(xml_text: str, *, max_urls: int = 200, base_url: str = "") -> FeedResult:
    """Parse RSS 2.0, RSS 1.0/RDF, or Atom XML safely without external entity expansion."""
    if not xml_text or not xml_text.strip():
        return FeedResult(feed_type="unknown", entry_urls=())

    try:
        root = etree.fromstring(xml_text.encode("utf-8", errors="ignore"), parser=_SAFE_XML_PARSER)
    except etree.XMLSyntaxError:
        return FeedResult(feed_type="unknown", entry_urls=())
    if root is None or not isinstance(root.tag, str):
        return FeedResult(feed_type="unknown", entry_urls=())

    root_name = etree.QName(root.tag).localname.lower()
    urls: list[str] = []
    seen: set[str] = set()

    def _add_url(raw_url: str) -> bool:
        candidate = raw_url.strip()
        if not candidate:
            return False
        if base_url and not candidate.startswith(("http://", "https://")):
            candidate = urljoin(base_url, candidate)
        if candidate.startswith(("http://", "https://")) and candidate not in seen:
            seen.add(candidate)
            urls.append(candidate)
            return len(urls) >= max_urls
        return False

    if root_name == "rss" or root_name == "rdf":
        for item in root.xpath(".//*[local-name()='item']"):
            matched = False
            for node in item.xpath("./*[local-name()='link']"):
                if isinstance(node.text, str) and node.text.strip():
                    matched = True
                    if _add_url(node.text):
                        return FeedResult(feed_type="rss", entry_urls=tuple(urls))
                    break
            if not matched:
                for guid in item.xpath("./*[local-name()='guid']"):
                    is_perm = str(guid.get("isPermaLink") or "true").strip().lower() != "false"
                    if is_perm and isinstance(guid.text, str) and _add_url(guid.text):
                        return FeedResult(feed_type="rss", entry_urls=tuple(urls))
        return FeedResult(feed_type="rss", entry_urls=tuple(urls))

    if root_name == "feed":
        for entry in root.xpath(".//*[local-name()='entry']"):
            chosen: str | None = None
            for link in entry.xpath("./*[local-name()='link']"):
                href = str(link.get("href") or "").strip()
                if not href:
                    continue
                if base_url and not href.startswith(("http://", "https://")):
                    href = urljoin(base_url, href)
                rel = str(link.get("rel") or "alternate").strip().lower()
                if not href.startswith(("http://", "https://")):
                    continue
                if rel == "alternate":
                    chosen = href
                    break
                if chosen is None:
                    chosen = href
            if chosen is not None and _add_url(chosen):
                return FeedResult(feed_type="atom", entry_urls=tuple(urls))
        return FeedResult(feed_type="atom", entry_urls=tuple(urls))

    return FeedResult(feed_type="unknown", entry_urls=())
