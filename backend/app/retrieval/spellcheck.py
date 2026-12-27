"""Fuzzy typo tolerance ('Did you mean?') using Damerau-Levenshtein distance."""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.database.models import VocabularyTerm

_SKIP_OPERATORS = frozenset({"AND", "OR", "NOT"})


def _is_spellcheck_word(token: str) -> bool:
    return 3 <= len(token) <= 32 and token.isalpha()


def damerau_levenshtein_distance(a: str, b: str, *, max_distance: int = 2) -> int:
    """Compute Optimal String Alignment distance with early length-difference pruning."""
    if a == b:
        return 0
    len_a = len(a)
    len_b = len(b)
    if abs(len_a - len_b) > max_distance:
        return max_distance + 1

    dp = [[0] * (len_b + 1) for _ in range(len_a + 1)]
    for i in range(len_a + 1):
        dp[i][0] = i
    for j in range(len_b + 1):
        dp[0][j] = j

    for i in range(1, len_a + 1):
        row_min = max_distance + 1
        ca = a[i - 1]
        for j in range(1, len_b + 1):
            cb = b[j - 1]
            cost = 0 if ca == cb else 1
            best = min(
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
                dp[i - 1][j - 1] + cost,
            )
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                best = min(best, dp[i - 2][j - 2] + 1)
            dp[i][j] = best
            if best < row_min:
                row_min = best
        if row_min > max_distance:
            return max_distance + 1
    return dp[len_a][len_b]


def _load_vocab_candidates(session: Session, *, limit: int = 5000) -> list[tuple[str, int]]:
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        try:
            rows = list(
                session.execute(
                    text(
                        """
                        SELECT term, doc
                        FROM documents_fts_vocab
                        WHERE length(term) >= 3
                        ORDER BY doc DESC, term ASC
                        LIMIT :limit
                        """
                    ),
                    {"limit": limit},
                )
            )
            if rows:
                return [(str(r[0]).lower(), int(r[1])) for r in rows]
        except (OperationalError, ProgrammingError):
            pass

    stmt = (
        select(VocabularyTerm.term, VocabularyTerm.document_frequency)
        .order_by(VocabularyTerm.document_frequency.desc(), VocabularyTerm.term.asc())
        .limit(limit)
    )
    return [(str(t).lower(), int(df)) for t, df in session.execute(stmt)]


def suggest_did_you_mean(session: Session, raw_query: str) -> str | None:
    """Return a corrected query string when plain terms are close misspellings of vocab words."""
    tokens = raw_query.strip().split()
    if not tokens:
        return None

    vocab = _load_vocab_candidates(session)
    if not vocab:
        return None
    vocab_set = {term for term, _ in vocab}

    corrected_tokens: list[str] = []
    changed = False

    for token in tokens:
        if (
            token in _SKIP_OPERATORS
            or ":" in token
            or token.startswith(("-", "+", '"', "("))
            or token.endswith(('"', "*", ")"))
            or not _is_spellcheck_word(token)
        ):
            corrected_tokens.append(token)
            continue

        lower = token.lower()
        if lower in vocab_set:
            corrected_tokens.append(token)
            continue

        max_dist = 1 if len(lower) <= 4 else 2
        best_term: str | None = None
        best_key: tuple[int, int, str] | None = None
        for cand_term, cand_df in vocab:
            if abs(len(cand_term) - len(lower)) > max_dist:
                continue
            dist = damerau_levenshtein_distance(lower, cand_term, max_distance=max_dist)
            if 1 <= dist <= max_dist:
                key = (dist, -cand_df, cand_term)
                if best_key is None or key < best_key:
                    best_key = key
                    best_term = cand_term

        if best_term is not None:
            corrected_tokens.append(best_term)
            changed = True
        else:
            corrected_tokens.append(token)

    if not changed:
        return None
    candidate = " ".join(corrected_tokens)
    return candidate if candidate.lower() != raw_query.strip().lower() else None
