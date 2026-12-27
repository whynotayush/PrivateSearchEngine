import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ImageResultGrid } from './components/ImageResultGrid';
import { InstantAnswerCard } from './components/InstantAnswerCard';
import { MobileMenuSheet } from './components/MobileMenuSheet';
import { OnboardingCard } from './components/OnboardingCard';
import { SearchBar } from './components/SearchBar';
import type { SearchResultItem } from './types/search';
import { resolveImageSrc } from './utils/format';

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe('v1.0.0 frontend upgrades', () => {
  it('blocks /api/v1/suggest network leaks when privateMode is enabled', async () => {
    const fetchSpy = vi.fn(
      async () => new Response(JSON.stringify({ query: 'sec', suggestions: [] })),
    );
    vi.stubGlobal('fetch', fetchSpy);

    render(
      <SearchBar
        query="secret"
        onQueryChange={vi.fn()}
        onSubmit={vi.fn()}
        recentHistory={[{ query: 'old query', timestamp: '2026-12-27T00:00:00Z', mode: 'keyword' }]}
        privateMode
      />,
    );
    await new Promise((r) => setTimeout(r, 220));
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('prefixes proxy image URLs with configured server origin and handles image errors', () => {
    window.localStorage.setItem('pse_server_url_v1', 'https://search.example.org');
    expect(
      resolveImageSrc(
        '/api/v1/images/proxy?url=https%3A%2F%2Fa.test%2Fi.png',
        'https://search.example.org',
      ),
    ).toBe('https://search.example.org/api/v1/images/proxy?url=https%3A%2F%2Fa.test%2Fi.png');

    const item: SearchResultItem = {
      document_id: 42,
      url: 'https://img.example.org/page',
      normalized_url: 'https://img.example.org/page',
      canonical_url: null,
      domain: 'img.example.org',
      title: 'Diagram',
      title_segments: [{ text: 'Diagram', highlighted: false }],
      snippet_segments: [],
      meta_description: '',
      language: 'en',
      author: null,
      published_at: null,
      crawled_at: '2026-12-27T00:00:00Z',
      word_count: 10,
      score: 1.0,
      explanation: null,
      image_meta: {
        image_url: 'https://img.example.org/pic.png',
        proxy_url: '/api/v1/images/proxy?url=https%3A%2F%2Fimg.example.org%2Fpic.png',
        alt_text: 'Sample pic',
        mime_type: 'image/png',
        width: 100,
        height: 100,
        license: null,
        source_page_url: 'https://img.example.org/page',
        source_domain: 'img.example.org',
      },
    };
    render(<ImageResultGrid results={[item]} onInspectDocument={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /load preview/i }));
    const img = screen.getByRole('img', { name: 'Sample pic' });
    expect(img).toHaveAttribute(
      'src',
      'https://search.example.org/api/v1/images/proxy?url=https%3A%2F%2Fimg.example.org%2Fpic.png',
    );
    fireEvent.error(img);
    expect(screen.getByText('Preview unavailable')).toBeInTheDocument();
  });

  it('renders color swatch for color instant answers and labels for v1.0.0 kinds', () => {
    render(
      <InstantAnswerCard
        answer={{
          kind: 'color',
          expression: '#1d4ed8',
          value: 'rgb(29, 78, 216)',
          detail: 'hsl(224, 76%, 48%)',
        }}
      />,
    );
    expect(screen.getByText(/Color Converter/i)).toBeInTheDocument();
    expect(screen.getByTestId('color-swatch')).toHaveStyle({ backgroundColor: '#1d4ed8' });
  });

  it('loads starter pack from OnboardingCard and triggers index refresh', async () => {
    const fetchSpy = vi.fn(async (input: RequestInfo | URL) => {
      expect(String(input)).toContain('/api/v1/ingest/starter-pack');
      return new Response(
        JSON.stringify({ indexed_count: 6, document_ids: [1, 2, 3, 4, 5, 6], skipped: [] }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      );
    });
    vi.stubGlobal('fetch', fetchSpy);
    const onIndexChanged = vi.fn();
    const onRunQuery = vi.fn();

    render(
      <OnboardingCard
        adminToken="tok"
        onIndexChanged={onIndexChanged}
        onOpenAdmin={vi.fn()}
        onRunStarterQuery={onRunQuery}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /load starter pack/i }));
    await waitFor(() => {
      expect(screen.getByText(/Indexed 6 local reference document/i)).toBeInTheDocument();
    });
    expect(onIndexChanged).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'bm25' }));
    expect(onRunQuery).toHaveBeenCalledWith('bm25');
  });

  it('renders MobileMenuSheet actions and invokes callback on tap', () => {
    const onOpenAdmin = vi.fn();
    const onClose = vi.fn();
    render(
      <MobileMenuSheet
        open
        onClose={onClose}
        indexedDocuments={12}
        filtersOpen={false}
        onOpenWorkspace={vi.fn()}
        onToggleFilters={vi.fn()}
        onOpenInsights={vi.fn()}
        onOpenAdmin={onOpenAdmin}
        onOpenSettings={vi.fn()}
      />,
    );
    expect(screen.getByText(/12 indexed document/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /crawl & index/i }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onOpenAdmin).toHaveBeenCalledTimes(1);
  });
});
