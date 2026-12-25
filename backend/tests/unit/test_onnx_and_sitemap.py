"""Unit tests for pure-Python WordPiece/ONNX provider and XXE-safe XML sitemap parser."""

from __future__ import annotations

from pathlib import Path

from app.crawler.sitemap import parse_sitemap_xml
from app.embeddings.onnx_provider import (
    ONNXTransformerEmbeddingProvider,
    WordPieceTokenizer,
)


def test_wordpiece_tokenizer_splits_subwords_and_pads() -> None:
    vocab = {
        "[PAD]": 0,
        "[UNK]": 100,
        "[CLS]": 101,
        "[SEP]": 102,
        "search": 10,
        "engine": 11,
        "##s": 12,
        "neural": 13,
    }
    tok = WordPieceTokenizer(vocab, max_length=16)
    ids, mask = tok.encode_batch(["Neural engines", "search"])
    assert ids.shape == (2, 5)
    assert list(ids[0]) == [101, 13, 11, 12, 102]
    assert list(mask[0]) == [1, 1, 1, 1, 1]
    assert list(ids[1]) == [101, 10, 102, 0, 0]
    assert list(mask[1]) == [1, 1, 1, 0, 0]


def test_onnx_provider_gracefully_reports_missing_artifacts(tmp_path: Path) -> None:
    provider = ONNXTransformerEmbeddingProvider(
        model_name="BAAI/bge-small-en-v1.5",
        model_version="1",
        model_dir=tmp_path / "missing_model",
    )
    assert provider.is_available() is False
    assert provider.load_error is not None
    assert "missing" in provider.load_error.lower()


def test_sitemap_parser_handles_urlset_sitemapindex_and_xxe() -> None:
    urlset_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://example.org/docs/a</loc></url>
      <url><loc>https://example.org/docs/b</loc></url>
      <url><loc>file:///etc/passwd</loc></url>
    </urlset>
    """
    res = parse_sitemap_xml(urlset_xml)
    assert res.page_urls == ("https://example.org/docs/a", "https://example.org/docs/b")
    assert res.nested_sitemaps == ()

    xxe_xml = """<?xml version="1.0"?>
    <!DOCTYPE foo [<!ENTITY secret SYSTEM "file:///etc/passwd">]>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://example.org/sitemap-1.xml</loc></sitemap>
      <sitemap><loc>&secret;</loc></sitemap>
    </sitemapindex>
    """
    xxe_res = parse_sitemap_xml(xxe_xml)
    assert xxe_res.nested_sitemaps == ("https://example.org/sitemap-1.xml",)
    assert xxe_res.page_urls == ()
