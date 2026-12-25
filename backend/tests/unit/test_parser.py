"""Unit tests for HTML extraction, boilerplate stripping, malformed HTML, and dedup."""

from __future__ import annotations

from datetime import UTC, datetime

from app.parser.deduplication import (
    compute_content_hash,
    compute_simhash,
    is_near_duplicate,
    simhash_hamming_distance,
)
from app.parser.html_parser import parse_html_document
from app.parser.text_cleaner import clean_text


def test_parse_html_extracts_metadata_and_strips_boilerplate() -> None:
    html = """
    <!doctype html>
    <html lang="en-US">
      <head>
        <title>  Information Retrieval &amp; BM25  </title>
        <meta name="description" content="Guide to modern search ranking." />
        <meta name="author" content="Ada Lovelace" />
        <link rel="canonical" href="/articles/bm25" />
        <script type="application/ld+json">
          {"@type": "Article", "datePublished": "2026-10-15T12:30:00Z"}
        </script>
        <style>.hidden { display: none; }</style>
      </head>
      <body>
        <nav><a href="/home">Home</a><a href="/about">About</a></nav>
        <div class="advertisement-banner">Buy Widgets Now!</div>
        <main>
          <h1>BM25 Ranking Explained</h1>
          <p>Okapi BM25 scores documents by term frequency and inverse document frequency.</p>
          <h2>Formula Parameters</h2>
          <p>Standard tuning uses k1 equals 1.2 and b equals 0.75 across document lengths.</p>
          <a href="https://example.org/related">Related Article</a>
        </main>
        <footer>Copyright 2026</footer>
        <script>console.log("tracking_noise");</script>
      </body>
    </html>
    """
    page = parse_html_document(html, base_url="https://example.org/posts/bm25")
    assert page.title == "Information Retrieval & BM25"
    assert page.meta_description == "Guide to modern search ranking."
    assert page.canonical_url == "https://example.org/articles/bm25"
    assert page.language == "en"
    assert page.author == "Ada Lovelace"
    assert page.published_at == datetime(2026, 10, 15, 12, 30, tzinfo=UTC)
    assert len(page.headings) == 2
    assert page.headings[0].level == 1
    assert page.headings[0].text == "BM25 Ranking Explained"
    assert "Okapi BM25 scores documents" in page.main_text
    assert "Buy Widgets Now" not in page.main_text
    assert "tracking_noise" not in page.main_text
    assert "Copyright 2026" not in page.main_text
    assert "https://example.org/related" in page.links


def test_malformed_html_fallback_extraction() -> None:
    malformed = (
        "<html><title>Broken Page</title><body><div><h1>Recovered Heading"
        "<p>Content survives unclosed tags"
    )
    page = parse_html_document(malformed, base_url="https://example.org/broken")
    assert page.title == "Broken Page"
    assert "Recovered Heading" in page.main_text
    assert "Content survives unclosed tags" in page.main_text


def test_text_cleaning_and_deduplication_simhash() -> None:
    assert clean_text("  Hello\u00a0World \n\n\n  Next\tLine  ") == "Hello World\n\nNext Line"

    base_passage = (
        "Private Search Engine builds an independent local inverted index and ranks "
        "public web pages with Okapi BM25, positional phrase intersection, and optional "
        "local semantic vector embeddings without relying on external search APIs or tracking "
        "user behavior across websites in daily engineering workflows. "
        "Every query result exposes exact term frequency, inverse document frequency, "
        "document length normalization, and snippet passages without HTML injection risks."
    )
    doc_a = f"{base_passage} Reliable ranking ensures reproducible evaluation."
    doc_b = f"{base_passage} Reliable ranking supports reproducible evaluation."
    doc_c = (
        "Baking artisan sourdough bread requires organic flour, filtered water, sea salt, "
        "patient overnight fermentation, and a preheated cast iron Dutch oven."
    )

    assert compute_content_hash(doc_a) == compute_content_hash(f"  {doc_a.upper()}  ")
    sim_a = compute_simhash(doc_a)
    sim_b = compute_simhash(doc_b)
    sim_c = compute_simhash(doc_c)

    assert simhash_hamming_distance(sim_a, sim_b) <= 5
    assert simhash_hamming_distance(sim_a, sim_c) > 12
    assert is_near_duplicate(sim_a, sim_b, max_distance=5) is True
    assert is_near_duplicate(sim_a, sim_c, max_distance=5) is False
