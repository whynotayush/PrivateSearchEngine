import type { SnippetSegment } from '../types/search';

export function HighlightedText({
  segments,
  fallback = '',
}: {
  segments: SnippetSegment[];
  fallback?: string;
}) {
  if (!segments || segments.length === 0) {
    return <span>{fallback}</span>;
  }

  return (
    <>
      {segments.map((segment, index) =>
        segment.highlighted ? (
          <mark key={`${index}-${segment.text}`} className="pse-highlight">
            {segment.text}
          </mark>
        ) : (
          <span key={`${index}-${segment.text}`}>{segment.text}</span>
        ),
      )}
    </>
  );
}
