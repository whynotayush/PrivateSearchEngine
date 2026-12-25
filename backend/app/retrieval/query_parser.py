"""Boolean, phrase, prefix, exclusion, parenthesized, and inline-filter query parser."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.indexing.tokenizer import TextAnalyzer
from app.security.validation import (
    sanitize_text_input,
    validate_domain_filter,
    validate_language_filter,
)

_TOKEN_SCAN_RE = re.compile(
    r'((?:intitle|inurl):"[^"]*"|[+-]?"[^"]*"|\(|\)|\S+)',
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class QueryAtom:
    """Single leaf matching primitive in the boolean query AST."""

    kind: Literal["term", "phrase", "prefix"]
    value: str
    phrase_offsets: tuple[tuple[str, int], ...] = ()
    required: bool = False


@dataclass(frozen=True, slots=True)
class ImplicitGroup:
    """Space-separated sequence of atoms without explicit AND/OR operators."""

    required_atoms: tuple[QueryAtom, ...] = ()
    optional_atoms: tuple[QueryAtom, ...] = ()


@dataclass(frozen=True, slots=True)
class AndExpr:
    """Logical conjunction where all child expressions must match."""

    children: tuple[QueryExpr, ...]


@dataclass(frozen=True, slots=True)
class OrExpr:
    """Logical disjunction where at least one child expression must match."""

    children: tuple[QueryExpr, ...]


QueryExpr = QueryAtom | ImplicitGroup | AndExpr | OrExpr


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    """Structured query AST produced from raw user search input."""

    raw_query: str
    normalized_query: str
    all_positive_terms: tuple[str, ...]
    must_terms: tuple[str, ...]
    optional_terms: tuple[str, ...]
    or_groups: tuple[tuple[str, ...], ...]
    must_not_terms: tuple[str, ...]
    exact_phrases: tuple[tuple[str, ...], ...]
    excluded_phrases: tuple[tuple[str, ...], ...]
    prefix_terms: tuple[str, ...]
    inline_domain: str | None
    inline_language: str | None
    has_explicit_and: bool
    has_explicit_or: bool
    expr: QueryExpr | None = None
    exact_phrase_offsets: tuple[tuple[tuple[str, int], ...], ...] = ()
    excluded_phrase_offsets: tuple[tuple[tuple[str, int], ...], ...] = ()
    excluded_domains: tuple[str, ...] = ()
    title_terms: tuple[str, ...] = ()
    url_terms: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.expr is None and not (
            self.all_positive_terms
            or self.exact_phrases
            or self.prefix_terms
            or self.or_groups
            or self.title_terms
            or self.url_terms
        )


def _balance_quotes(text: str) -> str:
    """Strip an unpaired trailing quote so malformed input degrades gracefully."""
    if text.count('"') % 2 == 1:
        last_idx = text.rfind('"')
        return text[:last_idx] + " " + text[last_idx + 1 :]
    return text


def _build_relative_phrase_offsets(
    text: str, analyzer: TextAnalyzer
) -> tuple[tuple[str, ...], tuple[tuple[str, int], ...]]:
    pairs = analyzer.tokenize_with_raw_positions(text)
    if not pairs:
        # Pure-stopword phrases keep their literal words so queries like "to be" can still run
        pairs = analyzer.tokenize_with_raw_positions(text, preserve_stopwords=True)
    if not pairs:
        return (), ()
    base_pos = pairs[0][1]
    terms = tuple(term for term, _ in pairs)
    offsets = tuple((term, pos - base_pos) for term, pos in pairs)
    return terms, offsets


def _collapse_implicit(atoms: list[QueryAtom]) -> QueryExpr:
    if len(atoms) == 1:
        return atoms[0]
    required = tuple(a for a in atoms if a.required or a.kind in {"phrase", "prefix"})
    optional = tuple(a for a in atoms if a not in required)
    return ImplicitGroup(required_atoms=required, optional_atoms=optional)


def _parse_expr_tokens(tokens: list[tuple[str, object]]) -> QueryExpr | None:
    """Recursive-descent boolean parser: OR (lowest) < AND < implicit group < atom/parens."""
    pos = 0
    length = len(tokens)

    def _peek() -> tuple[str, object] | None:
        return tokens[pos] if pos < length else None

    def _consume() -> tuple[str, object]:
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        return tok

    def _parse_or() -> QueryExpr | None:
        branches: list[QueryExpr] = []
        left = _parse_and()
        if left is not None:
            branches.append(left)
        while True:
            nxt = _peek()
            if nxt is not None and nxt[0] == "OR":
                _consume()
                right = _parse_and()
                if right is not None:
                    branches.append(right)
            else:
                break
        if not branches:
            return None
        return branches[0] if len(branches) == 1 else OrExpr(tuple(branches))

    def _parse_and() -> QueryExpr | None:
        factors: list[QueryExpr] = []
        left = _parse_implicit()
        if left is not None:
            factors.append(left)
        while True:
            nxt = _peek()
            if nxt is not None and nxt[0] == "AND":
                _consume()
                right = _parse_implicit()
                if right is not None:
                    factors.append(right)
            else:
                break
        if not factors:
            return None
        return factors[0] if len(factors) == 1 else AndExpr(tuple(factors))

    def _parse_implicit() -> QueryExpr | None:
        group_exprs: list[QueryExpr] = []
        pending_atoms: list[QueryAtom] = []

        def _flush_atoms() -> None:
            if pending_atoms:
                group_exprs.append(_collapse_implicit(list(pending_atoms)))
                pending_atoms.clear()

        while True:
            nxt = _peek()
            if nxt is None or nxt[0] in {"AND", "OR", "RPAREN"}:
                break
            if nxt[0] == "LPAREN":
                _flush_atoms()
                _consume()
                inner = _parse_or()
                if _peek() is not None and _peek()[0] == "RPAREN":  # type: ignore[index]
                    _consume()
                if inner is not None:
                    group_exprs.append(inner)
            elif nxt[0] == "ATOM":
                _consume()
                atom = nxt[1]
                assert isinstance(atom, QueryAtom)
                pending_atoms.append(atom)
            else:
                _consume()
        _flush_atoms()

        if not group_exprs:
            return None
        return group_exprs[0] if len(group_exprs) == 1 else AndExpr(tuple(group_exprs))

    # Drain any stray unmatched closing parens at top level gracefully
    parsed_roots: list[QueryExpr] = []
    while pos < length:
        if tokens[pos][0] in {"RPAREN", "AND", "OR"}:
            pos += 1
            continue
        segment = _parse_or()
        if segment is not None:
            parsed_roots.append(segment)
    if not parsed_roots:
        return None
    return parsed_roots[0] if len(parsed_roots) == 1 else AndExpr(tuple(parsed_roots))


def parse_search_query(raw_query: str, analyzer: TextAnalyzer) -> ParsedQuery:
    """Parse phrases, AND/OR, (), +required, -excluded, prefix*, and strict site/lang filters."""
    cleaned = sanitize_text_input(raw_query, max_length=512)
    balanced = _balance_quotes(cleaned)
    raw_parts = _TOKEN_SCAN_RE.findall(balanced)

    must_terms: list[str] = []
    optional_terms: list[str] = []
    or_groups: list[tuple[str, ...]] = []
    must_not_terms: list[str] = []
    exact_phrases: list[tuple[str, ...]] = []
    exact_phrase_offsets: list[tuple[tuple[str, int], ...]] = []
    excluded_phrases: list[tuple[str, ...]] = []
    excluded_phrase_offsets: list[tuple[tuple[str, int], ...]] = []
    prefix_terms: list[str] = []
    inline_domain: str | None = None
    inline_language: str | None = None
    excluded_domains: list[str] = []
    title_terms: list[str] = []
    url_terms: list[str] = []

    has_explicit_and = False
    has_explicit_or = False
    expr_tokens: list[tuple[str, object]] = []

    for part in raw_parts:
        if part == "(":
            expr_tokens.append(("LPAREN", "("))
            continue
        if part == ")":
            expr_tokens.append(("RPAREN", ")"))
            continue
        # Only uppercase AND / OR act as boolean operators so natural queries ("rock and roll")
        # keep normal searchable words.
        if part == "AND":
            has_explicit_and = True
            expr_tokens.append(("AND", "AND"))
            continue
        if part == "OR":
            has_explicit_or = True
            expr_tokens.append(("OR", "OR"))
            continue

        lower_part = part.lower()
        if lower_part.startswith(("-site:", "-domain:")):
            _, _, candidate_domain = part.partition(":")
            validated = validate_domain_filter(candidate_domain)
            if not validated:
                raise ValueError("Inline -site:/-domain: filter must specify a valid hostname.")
            if validated not in excluded_domains:
                excluded_domains.append(validated)
            continue

        if lower_part.startswith(("site:", "domain:")):
            _, _, candidate_domain = part.partition(":")
            validated = validate_domain_filter(candidate_domain)
            if not validated:
                raise ValueError("Inline site:/domain: filter must specify a valid hostname.")
            inline_domain = validated
            continue

        if lower_part.startswith("intitle:"):
            _, _, raw_title = part.partition(":")
            stripped_title = raw_title.strip('"').strip()
            t_tokens = analyzer.tokenize(stripped_title)
            if not t_tokens:
                t_tokens = analyzer.tokenize(stripped_title, preserve_stopwords=True)
            for tok in t_tokens:
                if tok not in title_terms:
                    title_terms.append(tok)
            continue

        if lower_part.startswith("inurl:"):
            _, _, raw_url_tok = part.partition(":")
            cleaned_url_tok = raw_url_tok.strip('"').strip().lower()
            if cleaned_url_tok and cleaned_url_tok not in url_terms:
                url_terms.append(cleaned_url_tok)
            continue

        if lower_part.startswith("lang:"):
            _, _, candidate_lang = part.partition(":")
            validated = validate_language_filter(candidate_lang)
            if not validated:
                raise ValueError("Inline lang: filter must specify a valid language code.")
            inline_language = validated
            continue

        # Excluded phrase -"..."
        if part.startswith('-"') and part.endswith('"') and len(part) >= 3:
            p_terms, p_offsets = _build_relative_phrase_offsets(part[2:-1], analyzer)
            if p_terms:
                excluded_phrases.append(p_terms)
                excluded_phrase_offsets.append(p_offsets)
            continue

        # Exact phrase "..." or +"..."
        if (part.startswith('"') or part.startswith('+"')) and part.endswith('"'):
            inner = part[2:-1] if part.startswith('+"') else part[1:-1]
            p_terms, p_offsets = _build_relative_phrase_offsets(inner, analyzer)
            if p_terms:
                exact_phrases.append(p_terms)
                exact_phrase_offsets.append(p_offsets)
                expr_tokens.append(
                    (
                        "ATOM",
                        QueryAtom(
                            kind="phrase",
                            value=" ".join(p_terms),
                            phrase_offsets=p_offsets,
                            required=True,
                        ),
                    )
                )
            continue

        # Negated term -word
        if part.startswith("-") and len(part) > 1:
            neg_tokens = analyzer.tokenize(part[1:])
            if not neg_tokens:
                neg_tokens = analyzer.tokenize(part[1:], preserve_stopwords=True)
            must_not_terms.extend(neg_tokens)
            continue

        # Prefix term word*
        if part.endswith("*") and len(part) > 1:
            prefix_raw = part[1:-1] if part.startswith("+") else part[:-1]
            normalized_prefix = analyzer.normalize_term(prefix_raw, apply_stemming=False)
            if normalized_prefix:
                prefix_terms.append(normalized_prefix)
                expr_tokens.append(
                    (
                        "ATOM",
                        QueryAtom(
                            kind="prefix",
                            value=normalized_prefix,
                            required=True,
                        ),
                    )
                )
            continue

        is_required = part.startswith("+") and len(part) > 1
        token_source = part[1:] if is_required else part
        analyzed = analyzer.tokenize(token_source)
        if not analyzed:
            analyzed = analyzer.tokenize(token_source, preserve_stopwords=True)
        if not analyzed:
            continue

        for tok in analyzed:
            if is_required and tok not in must_terms:
                must_terms.append(tok)
            elif not is_required and tok not in optional_terms and tok not in must_terms:
                optional_terms.append(tok)
            expr_tokens.append(
                (
                    "ATOM",
                    QueryAtom(kind="term", value=tok, required=is_required),
                )
            )

    expr = _parse_expr_tokens(expr_tokens)

    # Populate legacy flat summary fields from AST for consumers inspecting ParsedQuery directly
    def _collect_or_groups(node: QueryExpr | None) -> None:
        if node is None:
            return
        if isinstance(node, OrExpr):
            group_terms: list[str] = []
            for child in node.children:
                if isinstance(child, QueryAtom) and child.kind == "term":
                    group_terms.append(child.value)
                else:
                    _collect_or_groups(child)
            if len(group_terms) >= 2:
                or_groups.append(tuple(dict.fromkeys(group_terms)))
        elif isinstance(node, AndExpr):
            for child in node.children:
                if isinstance(child, QueryAtom) and child.kind == "term":
                    if child.value not in must_terms:
                        must_terms.append(child.value)
                    if child.value in optional_terms:
                        optional_terms.remove(child.value)
                else:
                    _collect_or_groups(child)

    if has_explicit_and or has_explicit_or:
        _collect_or_groups(expr)

    all_positive: list[str] = []
    for tok in [*must_terms, *optional_terms]:
        if tok not in all_positive:
            all_positive.append(tok)
    for group in or_groups:
        for tok in group:
            if tok not in all_positive:
                all_positive.append(tok)
    for phrase in exact_phrases:
        for tok in phrase:
            if tok not in all_positive:
                all_positive.append(tok)

    dedup_prefixes = tuple(dict.fromkeys(prefix_terms))
    normalized_query = " ".join([*all_positive, *[f"{p}*" for p in dedup_prefixes]]).strip()

    return ParsedQuery(
        raw_query=cleaned,
        normalized_query=normalized_query,
        all_positive_terms=tuple(all_positive),
        must_terms=tuple(must_terms),
        optional_terms=tuple(optional_terms),
        or_groups=tuple(or_groups),
        must_not_terms=tuple(dict.fromkeys(must_not_terms)),
        exact_phrases=tuple(exact_phrases),
        excluded_phrases=tuple(excluded_phrases),
        prefix_terms=dedup_prefixes,
        inline_domain=inline_domain,
        inline_language=inline_language,
        has_explicit_and=has_explicit_and,
        has_explicit_or=has_explicit_or,
        expr=expr,
        exact_phrase_offsets=tuple(exact_phrase_offsets),
        excluded_phrase_offsets=tuple(excluded_phrase_offsets),
        excluded_domains=tuple(excluded_domains),
        title_terms=tuple(title_terms),
        url_terms=tuple(url_terms),
    )
