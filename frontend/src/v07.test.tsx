import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AdminDrawer } from './components/AdminDrawer';
import { ClusterGroup } from './components/ClusterGroup';
import { CodeResultCard } from './components/CodeResultCard';
import { ImageResultGrid } from './components/ImageResultGrid';
import { KnowledgeCard } from './components/KnowledgeCard';
import { QueryRefinementBar } from './components/QueryRefinementBar';
import type { SearchResultItem } from './types/search';

const sampleResult: SearchResultItem = {
  document_id: 99,
  url: 'https://docs.example.org/bm25.py',
  normalized_url: 'https://docs.example.org/bm25.py',
  canonical_url: null,
  domain: 'docs.example.org',
  title: 'BM25 Module',
  title_segments: [{ text: 'BM25 Module', highlighted: false }],
  snippet_segments: [{ text: 'def compute_bm25(): pass', highlighted: false }],
  meta_description: 'BM25 helper module',
  language: 'en',
  author: null,
  doc_type: 'code',
  programming_lang: 'python',
  published_at: null,
  crawled_at: '2026-12-27T00:00:00Z',
  word_count: 20,
  score: 2.5,
  explanation: null,
  code_meta: {
    programming_lang: 'python',
    symbols: ['compute_bm25'],
    snippet: 'def compute_bm25(tf):\n    return tf',
    line_count: 2,
  },
  image_meta: {
    image_url: 'https://docs.example.org/diagram.png',
    proxy_url: null,
    alt_text: 'BM25 architecture diagram',
    mime_type: 'image/png',
    width: 800,
    height: 400,
    license: null,
    source_page_url: 'https://docs.example.org/bm25.py',
    source_domain: 'docs.example.org',
  },
};

describe('v0.7.0 components', () => {
  it('renders KnowledgeCard facts safely from local JSON-LD', () => {
    const onInspect = vi.fn();
    render(
      <KnowledgeCard
        entity={{
          entity_type: 'SoftwareApplication',
          name: 'SQLite FTS5',
          description: 'Full-text virtual table engine',
          source_url: 'https://sqlite.org/fts5.html',
          source_domain: 'sqlite.org',
          source_format: 'json-ld',
          facts: [{ label: 'Author', value: 'D. Richard Hipp' }],
          same_as: [],
          image_url: null,
          document_id: 7,
        }}
        onInspectDocument={onInspect}
      />,
    );
    expect(screen.getByText('SQLite FTS5')).toBeInTheDocument();
    expect(screen.getByText('D. Richard Hipp')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /inspect extract/i }));
    expect(onInspect).toHaveBeenCalledWith(7);
  });

  it('blocks external images by default until user clicks Load preview', () => {
    render(<ImageResultGrid results={[sampleResult]} onInspectDocument={vi.fn()} />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /load preview/i }));
    expect(screen.getByRole('img', { name: 'BM25 architecture diagram' })).toHaveAttribute(
      'referrerpolicy',
      'no-referrer',
    );
  });

  it('renders CodeResultCard symbols and ClusterGroup expansion', () => {
    const onSym = vi.fn();
    render(
      <>
        <CodeResultCard result={sampleResult} onInspectDocument={vi.fn()} onSelectSymbol={onSym} />
        <ClusterGroup members={[sampleResult]} onInspectDocument={vi.fn()} />
        <QueryRefinementBar
          relatedQueries={['pagerank']}
          prfTerms={[{ term: 'saturation', weight: 0.42, source: 'prf' }]}
          onAppendTerm={onSym}
        />
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'compute_bm25' }));
    expect(onSym).toHaveBeenCalledWith('compute_bm25');
    fireEvent.click(screen.getByRole('button', { name: /\+ saturation/i }));
    expect(onSym).toHaveBeenCalledWith('saturation');
    fireEvent.click(screen.getByRole('button', { name: /similar \/ syndicated/i }));
    expect(screen.getAllByText('BM25 Module').length).toBeGreaterThanOrEqual(2);
  });

  it('AdminDrawer stays functional when some endpoints return 403 (Promise.allSettled)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/v1/stats')) {
          return new Response(
            JSON.stringify({
              total_documents: 3,
              total_tokens: 100,
              avg_doc_length: 33.3,
              vocabulary_size: 40,
              fts5_documents: 3,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model_name: null,
              top_domains: [],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/crawl/jobs')) {
          return new Response(
            JSON.stringify([
              {
                id: 5,
                seed_urls: ['https://example.org/'],
                status: 'queued',
                max_depth: 1,
                max_pages: 5,
                allowed_domains: [],
                blocked_domains: [],
                pages_discovered: 1,
                pages_crawled: 0,
                pages_indexed: 0,
                pages_failed: 0,
                stop_requested: false,
                started_at: null,
                finished_at: null,
                created_at: '2026-12-27T00:00:00Z',
                attempts: [],
              },
            ]),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response(JSON.stringify({ detail: 'Forbidden' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    render(
      <AdminDrawer
        open
        onClose={vi.fn()}
        adminToken="crawl-only-key"
        onAdminTokenChange={vi.fn()}
        onIndexChanged={vi.fn()}
      />,
    );
    await waitFor(() => {
      expect(screen.getByText(/#5 · queued/)).toBeInTheDocument();
    });
    expect(screen.getByText('Docs: 3')).toBeInTheDocument();
  });
});
