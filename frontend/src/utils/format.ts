export function formatDisplayDate(isoDate: string | null | undefined): string {
  if (!isoDate) return 'Unknown date';
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) return 'Unknown date';
  return parsed.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

export function isSafeHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function resolveImageSrc(rawUrl: string, serverOrigin: string): string {
  if (!rawUrl) return '';
  if (rawUrl.startsWith('/api/v1/images/proxy')) {
    return `${serverOrigin}${rawUrl}`;
  }
  return rawUrl;
}
