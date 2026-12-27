"""Boolean, phrase, prefix, exclusion, parenthesized, and inline-filter query parser."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.indexing.tokenizer import TextAnalyzer
from app.security.validation import (
    sanitize_text_input,
    validate_domain_filter,
    validate_language_filter,
)

_TOKEN_SCAN_RE = re.compile(
    r'((?:intitle|inurl|title|exact|intext|author|collection|source|type|filetype|before|after|prog|symbol):"[^"]*"'
    r'|-(?:intitle|title|inurl):(?:"[^"]*"|[^\s()]+)'
    r'|[+-]?"[^"]*"|\(|\)|[^\s()]+)',
    re.IGNORECASE,
)
_NEAR_RE = re.compile(r"^NEAR/(\d{1,2})$", re.IGNORECASE)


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
    excluded_title_terms: tuple[str, ...] = ()
    url_terms: tuple[str, ...] = ()
    excluded_url_terms: tuple[str, ...] = ()
    intext_terms: tuple[str, ...] = ()
    before_date: str | None = None
    after_date: str | None = None
    file_types: tuple[str, ...] = ()
    author_query: str | None = None
    collection_name: str | None = None
    source_name: str | None = None
    doc_type: str | None = None
    near_clauses: tuple[tuple[str, str, int], ...] = ()
    programming_lang: str | None = None
    symbols: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self.expr is None and not (
            self.all_positive_terms
            or self.exact_phrases
            or self.prefix_terms
            or self.or_groups
            or self.title_terms
            or self.url_terms
            or self.intext_terms
            or self.file_types
            or self.author_query
            or self.collection_name
            or self.source_name
            or self.doc_type
            or self.before_date
            or self.after_date
            or self.near_clauses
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
    excluded_title_terms: list[str] = []
    url_terms: list[str] = []
    excluded_url_terms: list[str] = []
    intext_terms: list[str] = []
    before_date: str | None = None
    after_date: str | None = None
    file_types: list[str] = []
    author_query: str | None = None
    collection_name: str | None = None
    source_name: str | None = None
    doc_type: str | None = None
    near_clauses: list[tuple[str, str, int]] = []
    programming_lang: str | None = None
    symbols: list[str] = []
    negate_next = False

    # Pre-scan inline lang: so all query terms use the requested language profile/stemmer.
    active_query_lang: str | None = None
    for probe in raw_parts:
        if probe.lower().startswith("lang:"):
            _, _, cand_lang = probe.partition(":")
            validated_pre = validate_language_filter(cand_lang)
            if validated_pre:
                active_query_lang = validated_pre
                break

    has_explicit_and = False
    has_explicit_or = False
    expr_tokens: list[tuple[str, object]] = []

    idx = 0
    while idx < len(raw_parts):
        part = raw_parts[idx]
        idx += 1
        if part == "NOT":
            negate_next = True
            continue
        if _NEAR_RE.match(part) and idx < len(raw_parts) and (optional_terms or must_terms):
            near_m = _NEAR_RE.match(part)
            assert near_m is not None
            dist = max(1, min(50, int(near_m.group(1))))
            prev_term = (
                must_terms[-1]
                if (must_terms and not optional_terms)
                else (optional_terms[-1] if optional_terms else must_terms[-1])
            )
            next_raw = raw_parts[idx]
            idx += 1
            next_toks = analyzer.tokenize(next_raw, language=active_query_lang)
            if next_toks:
                near_clauses.append((prev_term, next_toks[0], dist))
                if next_toks[0] not in optional_terms and next_toks[0] not in must_terms:
                    optional_terms.append(next_toks[0])
                expr_tokens.append(("ATOM", QueryAtom(kind="term", value=next_toks[0])))
            continue
        if negate_next:
            negate_next = False
            low_n = part.lower()
            if part in {"(", ")", "AND", "OR"}:
                pass
            elif low_n.startswith(("intitle:", "title:", "inurl:", "site:", "domain:")) or (
                not part.startswith("-") and ":" not in part
            ):
                part = f"-{part}"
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

        if lower_part.startswith(("-intitle:", "-title:")):
            _, _, raw_t = part.partition(":")
            for tok in analyzer.tokenize(raw_t.strip('"').strip(), language=active_query_lang):
                if tok not in excluded_title_terms:
                    excluded_title_terms.append(tok)
            continue

        if lower_part.startswith("-inurl:"):
            _, _, raw_u = part.partition(":")
            cu = raw_u.strip('"').strip().lower()
            if cu and cu not in excluded_url_terms:
                excluded_url_terms.append(cu)
            continue

        if lower_part.startswith(("intitle:", "title:")):
            _, _, raw_title = part.partition(":")
            stripped_title = raw_title.strip('"').strip()
            t_tokens = analyzer.tokenize(stripped_title, language=active_query_lang)
            if not t_tokens:
                t_tokens = analyzer.tokenize(
                    stripped_title, preserve_stopwords=True, language=active_query_lang
                )
            for tok in t_tokens:
                if tok not in title_terms:
                    title_terms.append(tok)
            continue

        if lower_part.startswith("intext:"):
            _, _, raw_txt = part.partition(":")
            for tok in analyzer.tokenize(raw_txt.strip('"').strip(), language=active_query_lang):
                if tok not in intext_terms:
                    intext_terms.append(tok)
                if tok not in optional_terms and tok not in must_terms:
                    optional_terms.append(tok)
                expr_tokens.append(("ATOM", QueryAtom(kind="term", value=tok, required=True)))
            continue

        if lower_part.startswith("exact:"):
            _, _, raw_ex = part.partition(":")
            inner = raw_ex.strip('"').strip()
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

        if lower_part.startswith(("before:", "after:")):
            op_name, _, raw_d = part.partition(":")
            d_clean = raw_d.strip('"').strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_clean):
                raise ValueError(f"Inline {op_name}: filter must use YYYY-MM-DD format.")
            try:
                date.fromisoformat(d_clean)
            except ValueError as exc:
                raise ValueError(f"Inline {op_name}: date '{d_clean}' is invalid.") from exc
            if op_name.lower() == "before":
                before_date = d_clean
            else:
                after_date = d_clean
            continue

        if lower_part.startswith("prog:"):
            _, _, raw_p = part.partition(":")
            p_clean = raw_p.strip('"').strip().lower()[:32]
            if not re.match(r"^[a-z0-9_+#.-]{1,32}$", p_clean):
                raise ValueError("Inline prog: filter must be a valid language identifier.")
            programming_lang = p_clean
            continue

        if lower_part.startswith("symbol:"):
            _, _, raw_sym = part.partition(":")
            sym_clean = raw_sym.strip('"').strip()[:64]
            if sym_clean and sym_clean not in symbols:
                symbols.append(sym_clean)
            continue

        if lower_part.startswith("filetype:"):
            _, _, raw_ft = part.partition(":")
            ft_clean = raw_ft.strip('"').strip().lstrip(".").lower()
            if not re.match(r"^[a-z0-9]{1,16}$", ft_clean):
                raise ValueError("Inline filetype: filter must be alphanumeric (e.g. pdf, md).")
            if ft_clean not in file_types:
                file_types.append(ft_clean)
            continue

        if lower_part.startswith("author:"):
            _, _, raw_auth = part.partition(":")
            auth_clean = raw_auth.strip('"').strip().lower()[:128]
            if auth_clean:
                author_query = auth_clean
            continue

        if lower_part.startswith("collection:"):
            _, _, raw_col = part.partition(":")
            col_clean = raw_col.strip('"').strip()[:128]
            if col_clean:
                collection_name = col_clean
            continue

        if lower_part.startswith("source:"):
            _, _, raw_src = part.partition(":")
            src_clean = raw_src.strip('"').strip()[:128]
            if src_clean:
                source_name = src_clean
            continue

        if lower_part.startswith("type:"):
            _, _, raw_tp = part.partition(":")
            tp_clean = raw_tp.strip('"').strip().lower()
            allowed_types = {
                "web",
                "news",
                "document",
                "documents",
                "bookmark",
                "bookmarks",
                "docs",
                "code",
                "images",
            }
            if tp_clean not in allowed_types:
                raise ValueError(f"Inline type: filter must be one of {sorted(allowed_types)}.")
            doc_type = (
                "document"
                if tp_clean == "documents"
                else ("bookmark" if tp_clean == "bookmarks" else tp_clean)
            )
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
            neg_tokens = analyzer.tokenize(part[1:], language=active_query_lang)
            if not neg_tokens:
                neg_tokens = analyzer.tokenize(
                    part[1:], preserve_stopwords=True, language=active_query_lang
                )
            must_not_terms.extend(neg_tokens)
            continue

        # Prefix term word*
        if part.endswith("*") and len(part) > 1:
            prefix_raw = part[1:-1] if part.startswith("+") else part[:-1]
            normalized_prefix = analyzer.normalize_term(
                prefix_raw, apply_stemming=False, language=active_query_lang
            )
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
        analyzed = analyzer.tokenize(token_source, language=active_query_lang)
        if not analyzed:
            analyzed = analyzer.tokenize(
                token_source, preserve_stopwords=True, language=active_query_lang
            )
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
        excluded_title_terms=tuple(excluded_title_terms),
        url_terms=tuple(url_terms),
        excluded_url_terms=tuple(excluded_url_terms),
        intext_terms=tuple(intext_terms),
        before_date=before_date,
        after_date=after_date,
        file_types=tuple(file_types),
        author_query=author_query,
        collection_name=collection_name,
        source_name=source_name,
        doc_type=doc_type,
        near_clauses=tuple(near_clauses),
        programming_lang=programming_lang,
        symbols=tuple(symbols),
    )
