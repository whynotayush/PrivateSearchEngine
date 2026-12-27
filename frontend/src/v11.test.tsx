import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Footer } from './components/Footer';
import { ResultCard } from './components/ResultCard';
import { ShortcutsModal } from './components/ShortcutsModal';
import type { SearchResultItem } from './types/search';

afterEach(() => {
  vi.unstubAllGlobals();
});

const resultSample: SearchResultItem = {
  document_id: 1,
  url: 'https://example.org/guide/bm25',
  normalized_url: 'https://example.org/guide/bm25',
  canonical_url: null,
  domain: 'example.org',
  title: 'BM25 Guide',
  title_segments: [{ text: 'BM25 Guide', highlighted: false }],
  snippet_segments: [{ text: 'Transparent ranking.', highlighted: false }],
  meta_description: 'Guide',
  language: 'en',
  author: null,
  published_at: null,
  crawled_at: '2026-12-27T00:00:00Z',
  word_count: 50,
  score: 1.5,
  explanation: null,
};

describe('v1.1.0 attribution and UX', () => {
  it('renders Footer with author credit, version, GitHub link, and shortcuts button', () => {
    const onOpen = vi.fn();
    render(<Footer version="1.1.0" onOpenShortcuts={onOpen} />);
    expect(screen.getByText(/Ayush Anshuman Rout/i)).toBeInTheDocument();
    expect(screen.getByText('v1.1.0')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Source/i })).toHaveAttribute(
      'href',
      'https://github.com/whynotayush/PrivateSearchEngine',
    );
    fireEvent.click(screen.getByRole('button', { name: /Shortcuts/i }));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('renders ShortcutsModal with keybindings and author credit', () => {
    render(<ShortcutsModal open onClose={vi.fn()} />);
    expect(screen.getByText('Keyboard Shortcuts & About')).toBeInTheDocument();
    expect(screen.getByText('j / k')).toBeInTheDocument();
    expect(screen.getByText(/Ayush Anshuman Rout/i)).toBeInTheDocument();
  });

  it('copies result URL via ResultCard Copy link button', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
    render(<ResultCard result={resultSample} onInspectDocument={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /Copy link to BM25 Guide/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('https://example.org/guide/bm25');
    });
    expect(screen.getByText('Copied')).toBeInTheDocument();
  });
});
