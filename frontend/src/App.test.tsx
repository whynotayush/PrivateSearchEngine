import { StrictMode } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { HighlightedText } from './components/HighlightedText';

describe('HighlightedText', () => {
  it('renders plain and highlighted text segments safely without HTML injection', () => {
    const payload = '<script>alert(1)</script>';
    render(
      <HighlightedText
        segments={[
          { text: 'Result about ', highlighted: false },
          { text: 'BM25', highlighted: true },
          { text: ` ${payload}`, highlighted: false },
        ]}
      />,
    );
    const mark = screen.getByText('BM25');
    expect(mark.tagName).toBe('MARK');
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
  });
});

describe('App search workflow', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.scrollTo = vi.fn();
    vi.restoreAllMocks();
  });

  it('submits a search query, displays highlighted results, and expands ranking explanation', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/v1/health')) {
        return new Response(
          JSON.stringify({
            status: 'ok',
            app_name: 'Private Search Engine',
            version: '0.6.0',
            database_ok: true,
            indexed_documents: 5,
            embeddings_enabled: false,
            embeddings_available: false,
            embedding_model: null,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/settings')) {
        return new Response(
          JSON.stringify({
            default_search_mode: 'keyword',
            default_page_size: 10,
            max_page_size: 50,
            bm25_k1: 1.2,
            bm25_b: 0.75,
            rrf_k: 60,
            keyword_weight: 0.65,
            semantic_weight: 0.35,
            freshness_weight: 0.1,
            safe_search_mode: 'moderate',
            history_retention_days: 30,
            embeddings_enabled: false,
            embeddings_available: false,
            embedding_model_name: 'BAAI/bge-small-en-v1.5',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/suggest')) {
        return new Response(JSON.stringify({ query: 'bm25', suggestions: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('/api/v1/search')) {
        return new Response(
          JSON.stringify({
            query: 'bm25 ranking',
            normalized_query: 'bm25 rank',
            requested_mode: 'keyword',
            effective_mode: 'keyword',
            total_results: 1,
            page: 1,
            page_size: 10,
            total_pages: 1,
            duration_ms: 2.35,
            instant_answer: {
              kind: 'calculator',
              expression: '2 + 3 * 10',
              value: '32',
              detail: 'Evaluated locally via safe AST arithmetic',
            },
            related_queries: ['pagerank', 'bm25f'],
            facets: {
              domains: [
                { value: 'ir.example.org', count: 1 },
                { value: 'docs.example.org', count: 1 },
              ],
              languages: [{ value: 'en', count: 1 }],
            },
            results: [
              {
                document_id: 42,
                url: 'https://ir.example.org/bm25',
                normalized_url: 'https://ir.example.org/bm25',
                canonical_url: null,
                domain: 'ir.example.org',
                title: 'BM25 Ranking Guide',
                title_segments: [
                  { text: 'BM25', highlighted: true },
                  { text: ' ', highlighted: false },
                  { text: 'Ranking', highlighted: true },
                  { text: ' Guide', highlighted: false },
                ],
                snippet_segments: [
                  { text: 'Exact ', highlighted: false },
                  { text: 'BM25', highlighted: true },
                  { text: ' formulation for retrieval.', highlighted: false },
                ],
                meta_description: 'BM25 ranking',
                language: 'en',
                author: 'IR Team',
                published_at: '2026-06-01T00:00:00Z',
                crawled_at: '2026-12-24T00:00:00Z',
                word_count: 150,
                score: 3.125,
                explanation: {
                  mode: 'keyword',
                  final_score: 3.125,
                  bm25_score: 1.85,
                  bm25_k1: 1.2,
                  bm25_b: 0.75,
                  term_breakdown: [
                    {
                      term: 'bm25',
                      term_frequency: 3,
                      title_frequency: 1,
                      headings_frequency: 1,
                      document_frequency: 1,
                      idf: 1.386,
                      bm25_component: 1.85,
                    },
                  ],
                  semantic_similarity: null,
                  rrf_keyword_rank: null,
                  rrf_semantic_rank: null,
                  rrf_score: null,
                  title_match_ratio: 1.0,
                  headings_match_ratio: 1.0,
                  exact_phrase_match: false,
                  freshness_score: 0.75,
                  domain_boost: 0.0,
                  query_coverage_ratio: 1.0,
                  signals_summary: ['BM25 lexical relevance score 1.850'],
                },
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('{}', { status: 404 });
    });

    vi.stubGlobal('fetch', fetchMock);

    render(<App />);
    const input = await screen.findByLabelText('Search query');
    fireEvent.change(input, { target: { value: 'bm25 ranking' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() => {
      expect(screen.getByText(/1 result\(s\) in 2\.35 ms/)).toBeInTheDocument();
    });
    expect(screen.getByText('ir.example.org')).toBeInTheDocument();
    expect(screen.getByText('32')).toBeInTheDocument();
    expect(screen.getByText(/zero external calls/i)).toBeInTheDocument();
    const domFacetBtn = screen.getByRole('button', { name: 'ir.example.org (1)' });
    expect(domFacetBtn).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: '+ pagerank' })).toBeInTheDocument();

    // Keyboard navigation: 'j' highlights first result card (wait for passive keydown effect)
    await waitFor(() => {
      fireEvent.keyDown(window, { key: 'j' });
      expect(document.querySelector('[data-focused="true"]')).not.toBeNull();
    });

    const whyButton = screen.getByRole('button', { name: /why ranked/i });
    fireEvent.click(whyButton);
    expect(screen.getByText(/BM25 lexical relevance score 1\.850/)).toBeInTheDocument();
    expect(screen.getByText('1.3860')).toBeInTheDocument();

    // Open and close Filters bar
    fireEvent.click(screen.getByRole('button', { name: /filters/i }));
    expect(screen.getByLabelText('Domain')).toBeInTheDocument();

    // Open Settings modal and clear local browser history
    fireEvent.click(screen.getByLabelText('Open search settings'));
    expect(screen.getByText('Search & Privacy Settings')).toBeInTheDocument();
    expect(screen.getByLabelText('Keyword Weight')).toBeInTheDocument();
    expect(screen.getByLabelText('Anchor Weight')).toBeInTheDocument();
    expect(screen.getByLabelText('Reranker Mode')).toBeInTheDocument();
    expect(screen.getByLabelText('Semantic Weight')).toBeInTheDocument();
    expect(screen.getByLabelText('Max Page Size')).toBeInTheDocument();
    expect(screen.getByLabelText('Embedding Model Name')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /clear browser history/i }));
    expect(screen.getByText('Cleared browser local search history.')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close settings'));
  });

  it('opens Insights modal, Crawl & Index drawer, Document inspector, and handles pagination', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/api/v1/health')) {
        return new Response(
          JSON.stringify({
            status: 'ok',
            app_name: 'Private Search Engine',
            version: '0.6.0',
            database_ok: true,
            indexed_documents: 12,
            embeddings_enabled: false,
            embeddings_available: false,
            embedding_model: null,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/settings')) {
        return new Response(
          JSON.stringify({
            default_search_mode: 'keyword',
            default_page_size: 5,
            max_page_size: 50,
            bm25_k1: 1.2,
            bm25_b: 0.75,
            rrf_k: 60,
            keyword_weight: 0.65,
            semantic_weight: 0.35,
            freshness_weight: 0.1,
            safe_search_mode: 'moderate',
            history_retention_days: 30,
            embeddings_enabled: false,
            embeddings_available: false,
            embedding_model_name: 'BAAI/bge-small-en-v1.5',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/stats')) {
        return new Response(
          JSON.stringify({
            total_documents: 12,
            total_tokens: 450,
            avg_doc_length: 37.5,
            vocabulary_size: 180,
            fts5_documents: 12,
            embeddings_available: false,
            embedding_model_name: null,
            top_domains: [{ host: 'ir.example.org', doc_count: 12 }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/history')) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: 1,
                query_text: 'bm25',
                mode: 'keyword',
                result_count: 12,
                created_at: '2026-12-24T00:00:00Z',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/documents/7')) {
        if (init?.method === 'DELETE') {
          return new Response(null, { status: 204 });
        }
        return new Response(
          JSON.stringify({
            id: 7,
            url: 'https://ir.example.org/doc7',
            normalized_url: 'https://ir.example.org/doc7',
            canonical_url: null,
            domain: 'ir.example.org',
            title: 'Indexed Doc 7',
            meta_description: 'Details',
            main_text: 'Full body text of doc 7.',
            headings: [{ level: 1, text: 'Indexed Doc 7' }],
            language: 'en',
            author: null,
            published_at: null,
            http_status: 200,
            word_count: 6,
            token_count: 4,
            is_duplicate_of_id: null,
            crawled_at: '2026-12-24T00:00:00Z',
            indexed_at: '2026-12-24T00:00:00Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/suggest')) {
        return new Response(JSON.stringify({ query: 'ir', suggestions: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('/api/v1/search')) {
        const parsed = new URL(url, 'http://localhost');
        const pageNum = Number(parsed.searchParams.get('page') || 1);
        return new Response(
          JSON.stringify({
            query: 'ir',
            normalized_query: 'ir',
            requested_mode: 'keyword',
            effective_mode: 'keyword',
            total_results: 12,
            page: pageNum,
            page_size: 5,
            total_pages: 3,
            duration_ms: 1.5,
            results: [
              {
                document_id: 7,
                url: 'https://ir.example.org/doc7',
                normalized_url: 'https://ir.example.org/doc7',
                canonical_url: null,
                domain: 'ir.example.org',
                title: 'Indexed Doc 7',
                title_segments: [{ text: 'Indexed Doc 7', highlighted: false }],
                snippet_segments: [{ text: 'Full body text.', highlighted: false }],
                meta_description: 'Details',
                language: 'en',
                author: null,
                published_at: null,
                crawled_at: '2026-12-24T00:00:00Z',
                word_count: 6,
                score: 2.1,
                explanation: null,
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/v1/crawl/jobs')) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response('{}', { status: 404 });
    });

    vi.stubGlobal('fetch', fetchMock);
    window.history.replaceState({}, '', '/');

    render(<App />);
    const input = await screen.findByLabelText('Search query');
    expect(input).toHaveAttribute('role', 'combobox');

    // Open Corpus Insights modal
    fireEvent.click(screen.getByRole('button', { name: /insights/i }));
    expect(await screen.findByText('Corpus Insights & Search History')).toBeInTheDocument();
    expect(await screen.findByText('ir.example.org')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close corpus insights'));

    // Open Crawl & Index drawer and confirm force reindex toggle, PageRank, and Backup buttons exist
    fireEvent.click(screen.getByRole('button', { name: /crawl & index/i }));
    expect(await screen.findByText('Crawler & Index Operations')).toBeInTheDocument();
    expect(screen.getByText(/force recompute all cached embedding vectors/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /compute pagerank/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /backup database/i })).toBeInTheDocument();
    expect(screen.getByText('API Keys (RBAC & Rotation)')).toBeInTheDocument();
    expect(screen.getByText('Admin Audit Log')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close operations drawer'));

    // Run search, inspect doc modal, and click page 2
    fireEvent.change(input, { target: { value: 'ir' } });
    fireEvent.submit(input.closest('form')!);
    expect(await screen.findByText('Indexed Doc 7')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /inspect indexed doc 7/i }));
    expect(await screen.findByText('Full body text of doc 7.')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close document inspector'));

    fireEvent.click(screen.getByRole('button', { name: '2' }));
    await waitFor(() => {
      expect(window.location.search).toContain('page=2');
    });
  });

  it('shows offline backend banner when health check fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('down', { status: 503 })),
    );
    window.history.replaceState({}, '', '/');
    render(<App />);
    expect(await screen.findByText(/backend status check failed/i)).toBeInTheDocument();
  });

  it('loads deep-linked query params cleanly under React StrictMode without hanging', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/v1/health')) {
          return new Response(
            JSON.stringify({
              status: 'ok',
              app_name: 'Private Search Engine',
              version: '0.6.0',
              database_ok: true,
              indexed_documents: 1,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/settings')) {
          return new Response(
            JSON.stringify({
              default_search_mode: 'keyword',
              default_page_size: 10,
              max_page_size: 50,
              bm25_k1: 1.2,
              bm25_b: 0.75,
              rrf_k: 60,
              keyword_weight: 0.65,
              semantic_weight: 0.35,
              freshness_weight: 0.1,
              safe_search_mode: 'moderate',
              history_retention_days: 30,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model_name: 'BAAI/bge-small-en-v1.5',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/search')) {
          const reqUrl = new URL(url, 'http://localhost');
          return new Response(
            JSON.stringify({
              query: 'bm25',
              normalized_query: 'bm25',
              requested_mode: reqUrl.searchParams.get('mode') || 'keyword',
              effective_mode: reqUrl.searchParams.get('mode') || 'keyword',
              total_results: 1,
              page: 1,
              page_size: Number(reqUrl.searchParams.get('size') || 10),
              total_pages: 1,
              duration_ms: 1.1,
              results: [
                {
                  document_id: 9,
                  url: 'https://ir.example.org/bm25',
                  normalized_url: 'https://ir.example.org/bm25',
                  canonical_url: null,
                  domain: 'ir.example.org',
                  title: 'Deep Link Doc',
                  title_segments: [{ text: 'Deep Link Doc', highlighted: false }],
                  snippet_segments: [{ text: 'Loaded under StrictMode.', highlighted: false }],
                  meta_description: null,
                  language: 'en',
                  author: null,
                  published_at: null,
                  crawled_at: '2026-12-25T00:00:00Z',
                  word_count: 10,
                  score: 1.5,
                  explanation: null,
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response('{}', { status: 404 });
      }),
    );

    window.history.replaceState({}, '', '/?q=bm25&mode=hybrid&page=1&size=20');
    render(
      <StrictMode>
        <App />
      </StrictMode>,
    );
    expect(await screen.findByText('Deep Link Doc')).toBeInTheDocument();
    expect(screen.queryByText(/searching local index/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Results per page')).toHaveValue('20');
    expect(screen.getByText(/Mode: hybrid/)).toBeInTheDocument();
  });

  it('supports clickable operator chips, domain cap filter, collapsed count, and offline cache clear', async () => {
    const seenSearchUrls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/v1/health')) {
          return new Response(
            JSON.stringify({
              status: 'ok',
              app_name: 'Private Search Engine',
              version: '0.6.0',
              database_ok: true,
              indexed_documents: 3,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/settings')) {
          return new Response(
            JSON.stringify({
              default_search_mode: 'keyword',
              default_page_size: 10,
              max_page_size: 50,
              bm25_k1: 1.2,
              bm25_b: 0.75,
              rrf_k: 60,
              keyword_weight: 0.65,
              semantic_weight: 0.35,
              freshness_weight: 0.1,
              safe_search_mode: 'moderate',
              history_retention_days: 30,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model_name: 'BAAI/bge-small-en-v1.5',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/suggest')) {
          return new Response(JSON.stringify({ query: '', suggestions: [] }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.includes('/api/v1/search')) {
          seenSearchUrls.push(url);
          const reqUrl = new URL(url, 'http://localhost');
          const mpd = Number(reqUrl.searchParams.get('max_per_domain') || 0);
          return new Response(
            JSON.stringify({
              query: reqUrl.searchParams.get('q') || '',
              normalized_query: 'bm25',
              requested_mode: 'keyword',
              effective_mode: 'keyword',
              total_results: mpd === 1 ? 2 : 3,
              collapsed_count: mpd === 1 ? 1 : 0,
              page: 1,
              page_size: 10,
              total_pages: 1,
              duration_ms: 1.2,
              results: [
                {
                  document_id: 1,
                  url: 'https://ir.example.org/one',
                  normalized_url: 'https://ir.example.org/one',
                  canonical_url: null,
                  domain: 'ir.example.org',
                  title: 'Signal Bar Doc',
                  title_segments: [{ text: 'Signal Bar Doc', highlighted: false }],
                  snippet_segments: [{ text: 'BM25 ranking details.', highlighted: false }],
                  meta_description: 'BM25 ranking details.',
                  language: 'en',
                  author: null,
                  published_at: null,
                  crawled_at: '2026-12-25T00:00:00Z',
                  word_count: 10,
                  score: 2.5,
                  explanation: {
                    mode: 'keyword',
                    final_score: 2.5,
                    bm25_score: 1.8,
                    bm25_k1: 1.2,
                    bm25_b: 0.75,
                    term_breakdown: [],
                    semantic_similarity: null,
                    rrf_keyword_rank: null,
                    rrf_semantic_rank: null,
                    rrf_score: null,
                    title_match_ratio: 1,
                    headings_match_ratio: 0,
                    exact_phrase_match: false,
                    freshness_score: 0.9,
                    domain_boost: 0,
                    query_coverage_ratio: 1,
                    signals_summary: ['BM25 lexical relevance score 1.800'],
                  },
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response('{}', { status: 404 });
      }),
    );

    window.history.replaceState({}, '', '/');
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'Operators' }));
    fireEvent.click(screen.getByRole('button', { name: 'intitle:' }));
    const input = screen.getByRole('combobox');
    expect(input).toHaveValue('intitle:');
    fireEvent.change(input, { target: { value: 'intitle:bm25' } });
    fireEvent.click(screen.getByRole('button', { name: /^search$/i }));
    expect(await screen.findByText('Signal Bar Doc')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Why ranked: Signal Bar Doc/i }));
    expect(screen.getByLabelText('Normalized signal bars')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Filters/i }));
    fireEvent.change(screen.getByLabelText('Max results per domain'), { target: { value: '1' } });
    expect(await screen.findByText(/1 collapsed by domain cap/i)).toBeInTheDocument();
    expect(seenSearchUrls.some((u) => u.includes('max_per_domain=1'))).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: /Open search settings/i }));
    fireEvent.click(screen.getByRole('button', { name: /Clear Offline Cache/i }));
    expect(
      await screen.findByText(/Offline cache API is unavailable|Cleared offline cached/i),
    ).toBeInTheDocument();
  });

  it('supports Private Search Mode (POST), Vertical tabs, Advanced Builder, and Workspace modal', async () => {
    const calls: Array<{ url: string; method: string; body?: string }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        calls.push({ url, method, body: typeof init?.body === 'string' ? init.body : undefined });
        if (url.includes('/api/v1/health')) {
          return new Response(
            JSON.stringify({
              status: 'ok',
              app_name: 'Private Search Engine',
              version: '0.6.0',
              database_ok: true,
              indexed_documents: 4,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model: null,
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/settings')) {
          return new Response(
            JSON.stringify({
              default_search_mode: 'keyword',
              default_page_size: 10,
              max_page_size: 50,
              bm25_k1: 1.2,
              bm25_b: 0.75,
              rrf_k: 60,
              keyword_weight: 0.65,
              semantic_weight: 0.35,
              freshness_weight: 0.1,
              safe_search_mode: 'moderate',
              history_retention_days: 30,
              store_search_history: false,
              offline_cache_enabled: false,
              embeddings_enabled: false,
              embeddings_available: false,
              embedding_model_name: 'BAAI/bge-small-en-v1.5',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/api/v1/search')) {
          return new Response(
            JSON.stringify({
              query: 'secret topic',
              normalized_query: 'secret topic',
              requested_mode: 'keyword',
              effective_mode: 'keyword',
              vertical: 'documents',
              private_mode: method === 'POST',
              total_results: 0,
              page: 1,
              page_size: 10,
              total_pages: 0,
              duration_ms: 1.0,
              results: [],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (
          url.includes('/api/v1/collections') ||
          url.includes('/api/v1/sources') ||
          url.includes('/api/v1/bookmarks') ||
          url.includes('/api/v1/saved-searches') ||
          url.includes('/api/v1/sessions')
        ) {
          return new Response(JSON.stringify([]), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        return new Response(JSON.stringify({ query: '', suggestions: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    window.history.replaceState({}, '', '/');
    render(<App />);

    // Toggle Private Search Mode -> uses POST /api/v1/search and avoids URL mutation
    fireEvent.click(screen.getByRole('button', { name: /^Private$/i }));
    expect(await screen.findByText(/Private Search Mode enabled/i)).toBeInTheDocument();

    const input = screen.getByLabelText('Search query');
    fireEvent.change(input, { target: { value: 'secret topic' } });
    fireEvent.submit(input.closest('form')!);
    await waitFor(() => {
      expect(calls.some((c) => c.url.includes('/api/v1/search') && c.method === 'POST')).toBe(true);
    });
    expect(window.location.search).toBe('');

    // Switch vertical tab to Documents
    fireEvent.click(screen.getByRole('tab', { name: 'Documents' }));
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.url.includes('/api/v1/search') &&
            c.method === 'POST' &&
            Boolean(c.body?.includes('"vertical":"documents"')),
        ),
      ).toBe(true);
    });

    // Open Advanced Search Builder
    fireEvent.click(screen.getByRole('button', { name: 'Advanced' }));
    expect(await screen.findByText('Advanced Search & Query Grammar')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close advanced search'));

    // Open Workspace modal
    fireEvent.click(screen.getByRole('button', { name: /workspace/i }));
    expect(await screen.findByText('Research Workspace & Sources')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Close workspace'));
  });
});
