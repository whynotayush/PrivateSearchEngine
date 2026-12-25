"""Unicode normalization, tokenization, stop-word handling, and stemming analyzer."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.indexing.stemmer import porter_stem

ENGLISH_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    }
)

_TOKEN_PATTERN = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class TokenSpan:
    """Raw surface token with character offsets in the source text."""

    raw: str
    normalized: str
    start: int
    end: int


def strip_accents(text: str) -> str:
    """Fold Unicode combining diacritics (e.g. café -> cafe)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


class TextAnalyzer:
    """Configurable text normalization, stop-word filtering, and stemming pipeline."""

    def __init__(
        self,
        *,
        enable_stemming: bool = True,
        remove_stopwords: bool = True,
        fold_accents: bool = True,
        min_token_length: int = 1,
        max_token_length: int = 64,
        stopwords: frozenset[str] = ENGLISH_STOPWORDS,
    ) -> None:
        self.enable_stemming = enable_stemming
        self.remove_stopwords = remove_stopwords
        self.fold_accents = fold_accents
        self.min_token_length = min_token_length
        self.max_token_length = max_token_length
        self.stopwords = stopwords

    def normalize_term(self, raw_term: str, *, apply_stemming: bool | None = None) -> str:
        """Normalize a single term (NFKC, strip punctuation, accent fold, lowercase, stem)."""
        nfkc = unicodedata.normalize("NFKC", raw_term)
        matches = _TOKEN_PATTERN.findall(nfkc)
        if not matches:
            return ""
        text = str(matches[0])
        if self.fold_accents:
            text = strip_accents(text)
        term = text.lower().strip()
        if len(term) < self.min_token_length:
            return ""
        use_stem = self.enable_stemming if apply_stemming is None else apply_stemming
        if use_stem:
            term = porter_stem(term)
        return term[: self.max_token_length]

    def tokenize_with_raw_positions(
        self, text: str, *, preserve_stopwords: bool = False
    ) -> list[tuple[str, int]]:
        """Tokenize text into (term, raw_word_position) pairs preserving stopword gaps."""
        if not text:
            return []
        positioned: list[tuple[str, int]] = []
        nfkc = unicodedata.normalize("NFKC", text)
        raw_pos = 0
        for match in _TOKEN_PATTERN.finditer(nfkc):
            raw = match.group(0)
            folded = strip_accents(raw) if self.fold_accents else raw
            lowered = folded.lower()
            if len(lowered) < self.min_token_length:
                continue
            pos = raw_pos
            raw_pos += 1
            if not preserve_stopwords and self.remove_stopwords and lowered in self.stopwords:
                continue
            stemmed = porter_stem(lowered) if self.enable_stemming else lowered
            if stemmed:
                positioned.append((stemmed[: self.max_token_length], pos))
        return positioned

    def tokenize(self, text: str, *, preserve_stopwords: bool = False) -> list[str]:
        """Analyze text into normalized index/query tokens."""
        return [
            term
            for term, _ in self.tokenize_with_raw_positions(
                text, preserve_stopwords=preserve_stopwords
            )
        ]

    def tokenize_with_spans(self, text: str) -> list[TokenSpan]:
        """Tokenize text while retaining character spans for safe snippet highlighting."""
        if not text:
            return []
        spans: list[TokenSpan] = []
        for match in _TOKEN_PATTERN.finditer(text):
            raw = match.group(0)
            normalized = self.normalize_term(raw)
            if normalized:
                spans.append(
                    TokenSpan(
                        raw=raw,
                        normalized=normalized,
                        start=match.start(),
                        end=match.end(),
                    )
                )
        return spans
