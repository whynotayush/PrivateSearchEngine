"""Pure-Python Porter Stemmer implementation for configurable term normalization."""

from __future__ import annotations

_VOWELS = frozenset("aeiou")


def _is_consonant(word: str, i: int) -> bool:
    ch = word[i]
    if ch in _VOWELS:
        return False
    if ch == "y":
        return i == 0 or not _is_consonant(word, i - 1)
    return True


def _measure(stem: str) -> int:
    """Calculate Porter VC measure m of a stem."""
    cv_sequence: list[str] = []
    for i in range(len(stem)):
        kind = "C" if _is_consonant(stem, i) else "V"
        if not cv_sequence or cv_sequence[-1] != kind:
            cv_sequence.append(kind)
    # Count VC transitions
    m = 0
    for i in range(len(cv_sequence) - 1):
        if cv_sequence[i] == "V" and cv_sequence[i + 1] == "C":
            m += 1
    return m


def _contains_vowel(stem: str) -> bool:
    return any(not _is_consonant(stem, i) for i in range(len(stem)))


def _ends_double_consonant(word: str) -> bool:
    return len(word) >= 2 and word[-1] == word[-2] and _is_consonant(word, len(word) - 1)


def _ends_cvc(word: str) -> bool:
    if len(word) < 3:
        return False
    return (
        _is_consonant(word, len(word) - 3)
        and not _is_consonant(word, len(word) - 2)
        and _is_consonant(word, len(word) - 1)
        and word[-1] not in {"w", "x", "y"}
    )


def porter_stem(word: str) -> str:
    """Apply the classic 5-step Porter stemming algorithm to a lowercase ASCII word."""
    w = word.lower().strip()
    if len(w) <= 2 or not w.isalpha() or not w.isascii():
        return w

    # Step 1a
    if w.endswith("sses") or w.endswith("ies"):
        w = w[:-2]
    elif w.endswith("ss"):
        pass
    elif w.endswith("s"):
        w = w[:-1]

    # Step 1b
    step1b_second_pass = False
    if w.endswith("eed"):
        stem = w[:-3]
        if _measure(stem) > 0:
            w = w[:-1]
    elif w.endswith("ed"):
        stem = w[:-2]
        if _contains_vowel(stem):
            w = stem
            step1b_second_pass = True
    elif w.endswith("ing"):
        stem = w[:-3]
        if _contains_vowel(stem):
            w = stem
            step1b_second_pass = True

    if step1b_second_pass:
        if w.endswith(("at", "bl", "iz")):
            w += "e"
        elif _ends_double_consonant(w) and not w.endswith(("l", "s", "z")):
            w = w[:-1]
        elif _measure(w) == 1 and _ends_cvc(w):
            w += "e"

    # Step 1c
    if w.endswith("y") and _contains_vowel(w[:-1]):
        w = w[:-1] + "i"

    # Step 2
    step2_map = (
        ("ational", "ate"),
        ("tional", "tion"),
        ("enci", "ence"),
        ("anci", "ance"),
        ("izer", "ize"),
        ("bli", "ble"),
        ("alli", "al"),
        ("entli", "ent"),
        ("eli", "e"),
        ("ousli", "ous"),
        ("ization", "ize"),
        ("ation", "ate"),
        ("ator", "ate"),
        ("alism", "al"),
        ("iveness", "ive"),
        ("fulness", "ful"),
        ("ousness", "ous"),
        ("aliti", "al"),
        ("iviti", "ive"),
        ("biliti", "ble"),
        ("logi", "log"),
    )
    for suffix, repl in step2_map:
        if w.endswith(suffix):
            stem = w[: -len(suffix)]
            if _measure(stem) > 0:
                w = stem + repl
            break

    # Step 3
    step3_map = (
        ("icate", "ic"),
        ("ative", ""),
        ("alize", "al"),
        ("iciti", "ic"),
        ("ical", "ic"),
        ("ful", ""),
        ("ness", ""),
    )
    for suffix, repl in step3_map:
        if w.endswith(suffix):
            stem = w[: -len(suffix)]
            if _measure(stem) > 0:
                w = stem + repl
            break

    # Step 4
    step4_suffixes = (
        "al",
        "ance",
        "ence",
        "er",
        "ic",
        "able",
        "ible",
        "ant",
        "ement",
        "ment",
        "ent",
        "ion",
        "ou",
        "ism",
        "ate",
        "iti",
        "ous",
        "ive",
        "ize",
    )
    for suffix in step4_suffixes:
        if w.endswith(suffix):
            stem = w[: -len(suffix)]
            if suffix == "ion":
                if stem.endswith(("s", "t")) and _measure(stem) > 1:
                    w = stem
            elif _measure(stem) > 1:
                w = stem
            break

    # Step 5a
    if w.endswith("e"):
        stem = w[:-1]
        m = _measure(stem)
        if m > 1 or (m == 1 and not _ends_cvc(stem)):
            w = stem

    # Step 5b
    if _measure(w) > 1 and _ends_double_consonant(w) and w.endswith("l"):
        w = w[:-1]

    return w


def _light_spanish_stem(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 3:
        return w
    for suffix in (
        "amientos",
        "imientos",
        "amiento",
        "imiento",
        "aciones",
        "uciones",
        "adores",
        "adoras",
        "acion",
        "ucion",
        "mente",
        "idades",
        "idad",
        "ando",
        "iendo",
        "aron",
        "ieron",
        "aban",
        "ian",
        "as",
        "es",
        "os",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    if w.endswith(("a", "e", "o", "s")) and len(w) >= 5:
        return w[:-1]
    return w


def _light_french_stem(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 3:
        return w
    for suffix in (
        "ements",
        "ations",
        "itions",
        "ateurs",
        "atrices",
        "ement",
        "ation",
        "ition",
        "ateur",
        "atrice",
        "euses",
        "euse",
        "ments",
        "ment",
        "aient",
        "ions",
        "ons",
        "ant",
        "ees",
        "es",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    if w.endswith(("e", "s", "x")) and len(w) >= 5:
        return w[:-1]
    return w


def _light_german_stem(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 3:
        return w
    for suffix in (
        "ungen",
        "heiten",
        "keiten",
        "schaften",
        "schaft",
        "ung",
        "heit",
        "keit",
        "lich",
        "isch",
        "sten",
        "ern",
        "end",
        "en",
        "er",
        "es",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    if w.endswith(("e", "n", "s", "t")) and len(w) >= 5:
        return w[:-1]
    return w


def _light_portuguese_stem(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 3:
        return w
    for suffix in (
        "amento",
        "imento",
        "acoes",
        "icoes",
        "acao",
        "icao",
        "mente",
        "idades",
        "idade",
        "istas",
        "ista",
        "ando",
        "endo",
        "indo",
        "ados",
        "idos",
        "ado",
        "ido",
        "es",
        "os",
        "as",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    if w.endswith(("a", "e", "o", "s")) and len(w) >= 5:
        return w[:-1]
    return w


def _light_italian_stem(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 3:
        return w
    for suffix in (
        "azione",
        "azioni",
        "mento",
        "menti",
        "mente",
        "atore",
        "atori",
        "ando",
        "endo",
        "ato",
        "ito",
        "uto",
        "ica",
        "ici",
        "ico",
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)]
    if w.endswith(("a", "e", "i", "o")) and len(w) >= 5:
        return w[:-1]
    return w


SUPPORTED_STEM_LANGUAGES = frozenset({"en", "es", "fr", "de", "pt", "it"})


def stem_word(word: str, language: str | None = "en") -> str:
    """Dispatch word stemming by ISO language prefix; never English-stem unrelated scripts."""
    lang = (language or "en").split("-", 1)[0].split("_", 1)[0].lower()
    if lang == "en":
        return porter_stem(word)
    if lang == "es":
        return _light_spanish_stem(word)
    if lang == "fr":
        return _light_french_stem(word)
    if lang == "de":
        return _light_german_stem(word)
    if lang == "pt":
        return _light_portuguese_stem(word)
    if lang == "it":
        return _light_italian_stem(word)
    return word.lower().strip()
