# Indexing Architecture, BM25 Mathematics, Semantic & Hybrid Ranking

## 1. Indexing Architecture (`app/indexing/`)

Private Search Engine implements a **dual-layer indexing architecture** behind explicit abstractions so both algorithmic transparency and SQLite-native speed are preserved without misrepresenting either layer:

1. **Custom Positional Inverted Index (`CustomInvertedIndex`)**:
   - Implemented from scratch in Python and persisted across normalized SQLite tables (`vocabulary_terms`, `postings`, `index_metadata`).
   - Stores per-term `document_frequency` ($df$), `total_term_frequency` ($ttf$), and per-document `Posting` rows with body `term_frequency`, `title_frequency`, `headings_frequency`, and raw body word `positions_json` (preserving stopword gaps for accurate `"exact phrase"` matching across stopwords).
   - Enables exact custom BM25 scoring with per-term breakdowns, positional gap intersection for `"exact phrase"` matching, morphological Porter stemming, wildcard-escaped `LIKE` prefix lookups, incremental re-indexing/deletion (including canonical duplicate promotion and stale embedding cleanup), and `verify_integrity()` invariant checking over DF, TTF, `total_tokens`, and `avgdl`.
   - `SearchService` runs queries in a single DB session with deferred `Document.main_text` loading, fetching full body text in one batch strictly for paginated display rows.
2. **SQLite FTS5 Virtual Table (`SQLiteFTS5Index`)**:
   - Uses SQLite's built-in C-level `FTS5` engine (`documents_fts` with `unicode61 remove_diacritics 2`) plus its `fts5vocab` view (`documents_fts_vocab`) synchronized transactionally alongside `CustomInvertedIndex`.
   - Provides native SQLite full-text ID-set parity cross-checking during `verify` and unstemmed surface-form autocomplete suggestions (while `lookup_postings` falls back to stemmed prefix matching when raw prefixes miss under stemming).

### Differences Between Custom Inverted Index and SQLite FTS5

| Capability | Custom Inverted Index (`CustomInvertedIndex`) | SQLite FTS5 (`documents_fts`) |
|---|---|---|
| Stemming & Tokenization | Custom `TextAnalyzer` (NFKC, accent fold, stopwords, configurable Porter stemmer) | SQLite built-in `unicode61` tokenizer |
| Storage | Normalized relational `vocabulary_terms` + `postings` | FTS5 B-tree inverted segments |
| Ranking Control | Exact configurable Okapi BM25 ($k_1, b$) + separate title/headings/phrase/freshness signals | Internal FTS5 negative `bm25()` rank |
| Explainability | Full per-term TF, DF, IDF, and BM25 score breakdown | Opaque aggregate rank scalar |
| Integrity Auditing | Explicit `verify_integrity()` over DF/TTF/avgdl invariants | Row-count parity check |

---

## 2. Okapi BM25 Mathematics (`app/ranking/bm25.py`)

For query $q = (q_1, \dots, q_m)$ and document $d$ of indexed body length $|d|$ in a corpus of $N$ canonical documents with average document length $\text{avgdl}$:

$$\text{IDF}(q_i) = \ln\left(1 + \frac{N - df(q_i) + 0.5}{df(q_i) + 0.5}\right)$$

$$\text{BM25}(q, d) = \sum_{i=1}^{m} \text{IDF}(q_i) \cdot \frac{\text{TF}(q_i, d) \cdot (k_1 + 1)}{\text{TF}(q_i, d) + k_1 \cdot \left(1 - b + b \cdot \frac{|d|}{\text{avgdl}}\right)}$$

- **Term Frequency ($\text{TF}(q_i, d)$)**: Occurrences of normalized term $q_i$ in document $d$'s body. Controlled by saturation parameter $k_1 \ge 0$ (default $1.2$), which prevents high-frequency spam from scaling relevance linearly.
- **Inverse Document Frequency ($\text{IDF}(q_i)$)**: Measures term rarity across the corpus. Using the smooth Robertson–Sparck Jones formulation guarantees non-negative IDF values even on small corpora.
- **Document Length Normalization ($|d| / \text{avgdl}$)**: Controlled by $b \in [0, 1]$ (default $0.75$). $b = 1.0$ applies full length normalization; $b = 0.0$ disables length penalty.

### Transparent Additional Ranking Signals (`app/ranking/ranking_engine.py`)

`RankingEngine` combines exact BM25 with explicit, measurable signals (never invented heuristics):
- `title_match_ratio`: fraction of query terms present in the page title.
- `headings_match_ratio`: fraction of query terms present in `h1`–`h6` headings.
- `exact_phrase_match`: boolean bonus when positional intersection verifies exact consecutive phrases.
- `query_coverage_ratio`: fraction of query terms present in the document.
- `freshness_score`: exponential time decay $0.5^{\text{age\_days} / 180}$ using `published_at` or `crawled_at`.
- `pagerank_score`: normalized $[0, 1]$ damped power-iteration hyperlink authority (`damping = 0.85`, uniform dangling-node redistribution) computed over `page_links` (`app/ranking/pagerank.py`).
- `anchor_match_ratio`: fraction of query terms matched inside incoming hyperlink `PageLink.anchor_text` (excluding generic stop anchors such as `"click here"` and `"read more"`).
- `proximity_score` & `rerank_score`: optional second-stage reranking (`app/ranking/reranker.py`) supporting `proximity` (minimum covering window via $O(T \log Q)$ k-way min-heap, `0.8 * tightness + 0.2` in-order bonus) and optional `onnx_cross_encoder`.
- `domain_boost`: optional match when query text references non-TLD host domain labels.

### Multi-Language Stemming, CJK Bigrams & IVF-Flat ANN Index
- `stem_word(word, language)` supports `en` (Porter), `es`, `fr`, and `de` light stemmers; `TextAnalyzer` emits overlapping character bigrams for contiguous CJK runs (Han, Hiragana, Katakana, Hangul).
- `VectorStore` builds a deterministic spherical K-Means++ `IVFFlatIndex` (`app/embeddings/ann_index.py`) when corpus vector count reaches `PSE_VECTOR_ANN_THRESHOLD` (default `512`).

### BM25F Field-Weighted Scoring, Fuzzy Spellcheck & Instant Answers
- `BM25Scorer.score_term_bm25f()` applies field weights (`body = 1.0`, `headings = 2.0`, `title = 3.0`) with independent length normalization (`b_headings = 0.5`, `b_title = 0.35`) before saturation, while preserving analytical `score_term()` for single-field Okapi BM25 tests.
- On zero-hit queries, `app/retrieval/spellcheck.py` computes Optimal String Alignment Damerau-Levenshtein distance against unstemmed `documents_fts_vocab` (falling back to `vocabulary_terms`) to emit `"did_you_mean"` suggestions.
- On page 1, `app/retrieval/instant_answers.py` evaluates math expressions (pure-Python safe AST, zero `eval()`), unit conversions, and number-base conversions strictly locally with zero outbound network requests.

### Boolean Query Precedence (`app/retrieval/query_parser.py`)

Queries parse into a recursive-descent boolean AST with precedence `OR < AND < implicit group < atom/parentheses`, uppercase-only `AND`/`OR` operators, balanced-quote handling, relative stopword-gap offsets for `"exact phrase"` and `-"excluded phrase"`, and strict validation of inline `site:`, `domain:`, and `lang:` filters (returning HTTP `400` on invalid values).

---

## 3. Optional Semantic Retrieval (`app/embeddings/`, `app/retrieval/semantic_retriever.py`)

- Controlled by `PSE_EMBEDDINGS_ENABLED` and `PSE_EMBEDDING_PROVIDER` (`none`, `fastembed`, `onnx_local`, or `hash_test`).
- **`onnx_local` Provider (`app/embeddings/onnx_provider.py`)**: Pure-Python BERT/BGE/MiniLM-compatible `WordPieceTokenizer` paired with `onnxruntime` inference, enabling local transformer embeddings without PyTorch.
- **Core independence & live reload**: When disabled or when an embedding model is unavailable offline, `HybridRetriever` cleanly routes queries to keyword BM25 retrieval without errors. Updating embedding settings via `PUT /api/v1/settings` dynamically reloads `ModelManager` and invalidates cached matrices in `VectorStore`.
- **Model Version Tracking & Caching**: `document_embeddings` stores `model_name`, `model_version`, `dimensions`, `content_hash`, and L2-normalized `float32` vector bytes. Changing content or bumping `model_version` automatically marks documents for reindexing.
- **Cosine Similarity**: `VectorStore` normalizes stored and query vectors to unit L2 norm ($\|v\|_2 = 1$) and computes similarity via dot product $q_{\text{norm}} \cdot d_{\text{norm}}$.

---

## 4. Hybrid Ranking via Reciprocal Rank Fusion (`app/retrieval/result_merger.py`)

Raw BM25 scores (unbounded positive floats) and cosine similarities ($[-1, 1]$) live on incompatible scales. Rather than adding unnormalized raw scores, hybrid retrieval uses **Reciprocal Rank Fusion (RRF)**:

$$\text{RRF}(d) = w_{\text{kw}} \cdot \frac{1}{k_{\text{rrf}} + r_{\text{kw}}(d)} + w_{\text{sem}} \cdot \frac{1}{k_{\text{rrf}} + r_{\text{sem}}(d)} + (0.01 \cdot w_{\text{fresh}} \cdot \text{freshness}(d)) + (0.005 \cdot w_{\text{pr}} \cdot \text{pagerank}(d))$$

where $r_{\text{kw}}(d)$ and $r_{\text{sem}}(d)$ are the 1-based ranks of document $d$ in keyword and semantic result lists (omitting terms where a retriever did not match document $d$), $k_{\text{rrf}} = 60$ by default, and $w_{\text{kw}}, w_{\text{sem}}$ are configurable weights.

Every result returns a `RankingExplanation` payload exposing exact BM25 term details, RRF ranks, cosine similarity (if computed), and plain-English signal summaries.
