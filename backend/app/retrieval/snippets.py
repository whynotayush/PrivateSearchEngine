"""Passage-window snippet extraction and XSS-safe structured term highlighting."""

from __future__ import annotations

from dataclasses import dataclass

from app.indexing.tokenizer import TextAnalyzer, TokenSpan


@dataclass(frozen=True, slots=True)
class SnippetSegment:
    """Single safe text segment for React rendering without HTML injection."""

    text: str
    highlighted: bool


def _is_match_span(
    span: TokenSpan,
    *,
    highlight_terms: set[str],
    prefix_terms: tuple[str, ...],
    analyzer: TextAnalyzer,
    language: str | None = None,
) -> bool:
    if span.normalized in highlight_terms:
        return True
    if prefix_terms:
        surface = analyzer.normalize_term(span.raw, apply_stemming=False, language=language)
        if any(surface.startswith(prefix) for prefix in prefix_terms):
            return True
    return False


def _merge_overlapping_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or adjacent [start, end) ranges (fixes overlapping CJK bigrams)."""
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def build_highlighted_segments(
    text: str,
    *,
    highlight_terms: set[str],
    prefix_terms: tuple[str, ...] = (),
    analyzer: TextAnalyzer,
    language: str | None = None,
) -> list[SnippetSegment]:
    """Split text into plain and highlighted segments without HTML tags or duplicated overlaps."""
    if not text:
        return []

    spans = analyzer.tokenize_with_spans(text, language=language)
    if not spans or (not highlight_terms and not prefix_terms):
        return [SnippetSegment(text=text, highlighted=False)]

    raw_intervals = [
        (span.start, span.end)
        for span in spans
        if _is_match_span(
            span,
            highlight_terms=highlight_terms,
            prefix_terms=prefix_terms,
            analyzer=analyzer,
            language=language,
        )
    ]
    merged = _merge_overlapping_intervals(raw_intervals)
    if not merged:
        return [SnippetSegment(text=text, highlighted=False)]

    segments: list[SnippetSegment] = []
    cursor = 0
    for start, end in merged:
        if start > cursor:
            segments.append(SnippetSegment(text=text[cursor:start], highlighted=False))
        segments.append(SnippetSegment(text=text[start:end], highlighted=True))
        cursor = end

    if cursor < len(text):
        segments.append(SnippetSegment(text=text[cursor:], highlighted=False))

    return segments or [SnippetSegment(text=text, highlighted=False)]


def build_highlighted_snippet(
    main_text: str,
    fallback_description: str,
    *,
    highlight_terms: set[str],
    prefix_terms: tuple[str, ...] = (),
    analyzer: TextAnalyzer,
    max_chars: int = 240,
    language: str | None = None,
) -> list[SnippetSegment]:
    """Select the highest-density matching passage window and return safe highlighted segments."""
    source = (main_text or "").strip() or (fallback_description or "").strip()
    if not source:
        return []

    if len(source) <= max_chars:
        return build_highlighted_segments(
            source,
            highlight_terms=highlight_terms,
            prefix_terms=prefix_terms,
            analyzer=analyzer,
            language=language,
        )

    spans = analyzer.tokenize_with_spans(source, language=language)
    matched_spans = [
        s
        for s in spans
        if _is_match_span(
            s,
            highlight_terms=highlight_terms,
            prefix_terms=prefix_terms,
            analyzer=analyzer,
            language=language,
        )
    ]

    if not matched_spans:
        clipped = source[:max_chars].rsplit(" ", 1)[0].strip()
        return [SnippetSegment(text=f"{clipped} …", highlighted=False)]

    # Find window maximizing distinct matched query terms then total matches
    best_start = 0
    best_score = (-1, -1)
    right = 0
    for left, left_span in enumerate(matched_spans):
        window_limit = left_span.start + max_chars - 40
        while right < len(matched_spans) and matched_spans[right].end <= window_limit:
            right += 1
        window_slice = matched_spans[left:right]
        distinct = len({s.normalized for s in window_slice})
        total = len(window_slice)
        if (distinct, total) > best_score:
            best_score = (distinct, total)
            best_start = max(0, left_span.start - 45)

    # Align window start and end cleanly to word boundaries
    if best_start > 0:
        space_after = source.find(" ", best_start)
        if space_after != -1 and space_after - best_start < 24:
            best_start = space_after + 1

    window_end = min(len(source), best_start + max_chars)
    if window_end < len(source):
        last_space = source.rfind(" ", best_start, window_end)
        if last_space > best_start + 60:
            window_end = last_space

    excerpt = source[best_start:window_end].strip()
    segments = build_highlighted_segments(
        excerpt,
        highlight_terms=highlight_terms,
        prefix_terms=prefix_terms,
        analyzer=analyzer,
        language=language,
    )
    if best_start > 0 and segments:
        first = segments[0]
        segments[0] = SnippetSegment(text=f"… {first.text}", highlighted=first.highlighted)
    if window_end < len(source) and segments:
        last = segments[-1]
        segments[-1] = SnippetSegment(text=f"{last.text} …", highlighted=last.highlighted)
    return segments
