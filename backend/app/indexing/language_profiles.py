"""Modular multilingual profiles: stop words, script-aware detection, and language routing."""

from __future__ import annotations

import re

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
_BENGALI_RE = re.compile(r"[\u0980-\u09ff]")
_ODIA_RE = re.compile(r"[\u0b00-\u0b7f]")
_HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

LANGUAGE_STOPWORDS: dict[str, frozenset[str]] = {
    "es": frozenset(
        {
            "el",
            "la",
            "los",
            "las",
            "un",
            "una",
            "de",
            "del",
            "en",
            "y",
            "o",
            "que",
            "es",
            "por",
            "para",
            "con",
            "su",
            "al",
            "se",
            "no",
        }
    ),
    "fr": frozenset(
        {
            "le",
            "la",
            "les",
            "un",
            "une",
            "des",
            "de",
            "du",
            "en",
            "et",
            "ou",
            "que",
            "est",
            "pour",
            "par",
            "avec",
            "dans",
            "sur",
            "ce",
            "pas",
        }
    ),
    "de": frozenset(
        {
            "der",
            "die",
            "das",
            "ein",
            "eine",
            "und",
            "oder",
            "ist",
            "in",
            "im",
            "zu",
            "von",
            "mit",
            "auf",
            "fur",
            "für",
            "den",
            "dem",
            "nicht",
            "es",
        }
    ),
    "pt": frozenset(
        {
            "o",
            "a",
            "os",
            "as",
            "um",
            "uma",
            "de",
            "do",
            "da",
            "em",
            "e",
            "ou",
            "que",
            "por",
            "para",
            "com",
            "no",
            "na",
            "se",
            "nao",
            "não",
        }
    ),
    "it": frozenset(
        {
            "il",
            "lo",
            "la",
            "i",
            "gli",
            "le",
            "un",
            "una",
            "di",
            "del",
            "in",
            "e",
            "o",
            "che",
            "per",
            "con",
            "su",
            "da",
            "non",
            "si",
        }
    ),
    "hi": frozenset(
        {
            "का",
            "की",
            "के",
            "है",
            "हैं",
            "में",
            "से",
            "को",
            "और",
            "पर",
            "एक",
            "यह",
            "वह",
            "ने",
            "था",
            "थी",
            "भी",
        }
    ),
    "bn": frozenset(
        {"এর", "এবং", "হয়", "একটি", "এই", "ওই", "থেকে", "করে", "জন্য", "সাথে", "না", "কে", "ও", "বা"}
    ),
    "or": frozenset({"ଏବଂ", "ଏକ", "ଏହି", "ସେହି", "କରି", "ପାଇଁ", "ସହ", "ନାହିଁ", "କିମ୍ବା", "ଓ"}),
    "en": frozenset(
        {
            "the",
            "and",
            "for",
            "that",
            "this",
            "with",
            "from",
            "are",
            "was",
            "were",
            "have",
            "has",
            "not",
            "but",
            "into",
            "about",
            "which",
            "their",
        }
    ),
}

SUPPORTED_LANGUAGE_PROFILES = frozenset(
    {"en", "es", "fr", "de", "pt", "it", "hi", "bn", "or", "ja", "ko", "zh"}
)


def normalize_lang_code(language: str | None) -> str:
    if not language:
        return "en"
    primary = language.strip().lower().split("-", 1)[0].split("_", 1)[0].split(",", 1)[0].strip()
    return primary if len(primary) == 2 and primary.isalpha() else "en"


def detect_language_from_text(text: str) -> str | None:
    """Detect language reliably for distinct scripts and common Latin stopword distributions."""
    sample = text[:2000]
    if not sample.strip():
        return None
    length = max(1, len(sample))
    script_counts = [
        ("hi", len(_DEVANAGARI_RE.findall(sample))),
        ("bn", len(_BENGALI_RE.findall(sample))),
        ("or", len(_ODIA_RE.findall(sample))),
        ("ko", len(_HANGUL_RE.findall(sample))),
        ("ja", len(_KANA_RE.findall(sample))),
        ("zh", len(_HAN_RE.findall(sample))),
    ]
    best_script, best_count = max(script_counts, key=lambda x: x[1])
    if best_count >= 3 and (best_count / length) >= 0.05:
        return best_script

    words = [w.lower() for w in re.findall(r"[a-zA-ZÀ-ÿ]+", sample) if len(w) >= 1]
    if len(words) < 6:
        return None
    scores: dict[str, int] = {}
    for code in ("en", "es", "fr", "de", "pt", "it"):
        sw = LANGUAGE_STOPWORDS[code]
        scores[code] = sum(1 for w in words if w in sw)
    winner, win_score = max(scores.items(), key=lambda x: x[1])
    if win_score < 2:
        return None
    # Require clear margin over runner-up to avoid noisy mislabeling
    sorted_scores = sorted(scores.values(), reverse=True)
    if len(sorted_scores) >= 2 and win_score == sorted_scores[1]:
        return None
    return winner
