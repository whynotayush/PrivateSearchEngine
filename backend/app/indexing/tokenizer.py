"""Unicode normalization, tokenization, stop-word handling, and stemming analyzer."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.indexing.language_profiles import LANGUAGE_STOPWORDS, normalize_lang_code
from app.indexing.stemmer import stem_word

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

# Keep Indic vowel matras/signs attached to base letters so words never split mid-syllable.
_TOKEN_PATTERN = re.compile(
    r"(?:[^\W_]|[\u0900-\u097f\u0980-\u09ff\u0b00-\u0b7f])+",
    re.UNICODE,
)
_CJK_RUN_RE = re.compile(
    r"[\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+",
    re.UNICODE,
)


def _segment_cjk_token(token: str) -> list[str]:
    """Expand contiguous CJK runs into overlapping bigrams (singleton for length-1 runs)."""
    if not _CJK_RUN_RE.search(token):
        return [token]
    parts: list[str] = []
    pos = 0
    for match in _CJK_RUN_RE.finditer(token):
        if match.start() > pos:
            parts.append(token[pos : match.start()])
        run = match.group(0)
        if len(run) == 1:
            parts.append(run)
        else:
            for i in range(len(run) - 1):
                parts.append(run[i : i + 2])
        pos = match.end()
    if pos < len(token):
        parts.append(token[pos:])
    return [p for p in parts if p]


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
        default_language: str = "en",
    ) -> None:
        self.enable_stemming = enable_stemming
        self.remove_stopwords = remove_stopwords
        self.fold_accents = fold_accents
        self.min_token_length = min_token_length
        self.max_token_length = max_token_length
        self.stopwords = stopwords
        self.default_language = default_language

    def normalize_term(
        self,
        raw_term: str,
        *,
        apply_stemming: bool | None = None,
        language: str | None = None,
    ) -> str:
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
        if use_stem and not _CJK_RUN_RE.search(term):
            term = stem_word(term, language=language or self.default_language)
        return term[: self.max_token_length]

    def tokenize_with_raw_positions(
        self,
        text: str,
        *,
        preserve_stopwords: bool = False,
        language: str | None = None,
    ) -> list[tuple[str, int]]:
        """Tokenize text into (term, raw_word_position) pairs preserving stopword gaps and CJK."""
        if not text:
            return []
        active_lang = normalize_lang_code(language or self.default_language)
        active_stopwords = (
            LANGUAGE_STOPWORDS.get(active_lang, self.stopwords)
            if language is not None and active_lang != "en"
            else self.stopwords
        )
        positioned: list[tuple[str, int]] = []
        nfkc = unicodedata.normalize("NFKC", text)
        raw_pos = 0
        for match in _TOKEN_PATTERN.finditer(nfkc):
            raw = match.group(0)
            for piece in _segment_cjk_token(raw):
                is_cjk = bool(_CJK_RUN_RE.search(piece))
                is_indic = any(
                    ("\u0900" <= ch <= "\u097f")
                    or ("\u0980" <= ch <= "\u09ff")
                    or ("\u0b00" <= ch <= "\u0b7f")
                    for ch in piece
                )
                folded = (
                    strip_accents(piece)
                    if (self.fold_accents and not is_cjk and not is_indic)
                    else piece
                )
                lowered = folded.lower()
                if len(lowered) < self.min_token_length:
                    continue
                pos = raw_pos
                raw_pos += 1
                if (
                    not is_cjk
                    and not preserve_stopwords
                    and self.remove_stopwords
                    and lowered in active_stopwords
                ):
                    continue
                stemmed = (
                    stem_word(lowered, language=active_lang)
                    if (self.enable_stemming and not is_cjk and not is_indic)
                    else lowered
                )
                if stemmed:
                    positioned.append((stemmed[: self.max_token_length], pos))
        return positioned

    def tokenize(
        self,
        text: str,
        *,
        preserve_stopwords: bool = False,
        language: str | None = None,
    ) -> list[str]:
        """Analyze text into normalized index/query tokens."""
        return [
            term
            for term, _ in self.tokenize_with_raw_positions(
                text, preserve_stopwords=preserve_stopwords, language=language
            )
        ]

    def tokenize_with_spans(self, text: str, *, language: str | None = None) -> list[TokenSpan]:
        """Tokenize text with character spans for safe snippet highlighting (incl. CJK)."""
        if not text:
            return []
        active_lang = normalize_lang_code(language or self.default_language)
        spans: list[TokenSpan] = []
        for match in _TOKEN_PATTERN.finditer(text):
            raw = match.group(0)
            if _CJK_RUN_RE.search(raw):
                for cjk_match in _CJK_RUN_RE.finditer(raw):
                    run = cjk_match.group(0)
                    base_start = match.start() + cjk_match.start()
                    if len(run) == 1:
                        spans.append(
                            TokenSpan(
                                raw=run,
                                normalized=run,
                                start=base_start,
                                end=base_start + 1,
                            )
                        )
                    else:
                        for idx in range(len(run) - 1):
                            bg = run[idx : idx + 2]
                            spans.append(
                                TokenSpan(
                                    raw=bg,
                                    normalized=bg,
                                    start=base_start + idx,
                                    end=base_start + idx + 2,
                                )
                            )
                continue
            normalized = self.normalize_term(raw, language=active_lang)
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
