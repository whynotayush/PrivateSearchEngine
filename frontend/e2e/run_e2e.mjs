/**
 * Full-stack Playwright Chromium E2E test against a live FastAPI backend + Vite preview build.
 * Requires Playwright installed in NODE_PATH (executed by CI e2e-browser job).
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const BASE_URL = process.env.PSE_E2E_BASE_URL || 'http://127.0.0.1:4173';
const ADMIN_TOKEN = process.env.PSE_E2E_ADMIN_TOKEN || '';

async function waitForBackend(url, attempts = 30) {
  for (let i = 0; i < attempts; i += 1) {
    try {
      const res = await fetch(`${url}/api/v1/health`);
      if (res.ok) return await res.json();
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`Timed out waiting for ${url}/api/v1/health`);
}

async function seedTestDocument() {
  const md = [
    '# BM25 Retrieval Playbook',
    '',
    'BM25 ranking combines term frequency saturation and inverse document frequency.',
    '',
    '```python',
    'def compute_bm25(tf: int, idf: float) -> float:',
    '    return idf * (tf * 2.2) / (tf + 1.2)',
    '```',
  ].join('\n');
  const form = new FormData();
  form.append('file', new Blob([md], { type: 'text/markdown' }), 'bm25-playbook.md');
  const headers = ADMIN_TOKEN ? { Authorization: `Bearer ${ADMIN_TOKEN}` } : {};
  const res = await fetch(`${BASE_URL}/api/v1/ingest/upload`, {
    method: 'POST',
    headers,
    body: form,
  });
  assert.equal(res.status, 201, `Expected 201 uploading seed markdown, got ${res.status}`);
  const payload = await res.json();
  const docId = Array.isArray(payload.document_ids) ? payload.document_ids[0] : 0;
  assert.ok(docId > 0, `Expected positive document_id from upload, got ${JSON.stringify(payload)}`);
  return docId;
}

async function run() {
  const health = await waitForBackend(BASE_URL);
  assert.equal(health.database_ok, true, 'Backend database must be healthy');
  assert.equal(health.version, '1.1.0', `Expected version 1.1.0, got ${health.version}`);
  assert.match(health.author || '', /Ayush Anshuman Rout/i, 'Health response must credit author');

  const docId = await seedTestDocument();
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext();
  const page = await context.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const txt = msg.text();
      if (!txt.includes('401') && !txt.includes('403')) consoleErrors.push(txt);
    }
  });
  page.on('pageerror', (err) => pageErrors.push(err.message));

  try {
    // 1. Load home page, verify Starter Pack onboarding & footer attribution
    await page.goto(BASE_URL, { waitUntil: 'networkidle' });
    await page.waitForSelector('input[aria-label="Search query"]');
    await page.getByText(/Ayush Anshuman Rout/i).waitFor({ state: 'visible', timeout: 5000 });
    const icon192 = await fetch(`${BASE_URL}/icon-192.png`);
    assert.equal(icon192.status, 200, 'Expected /icon-192.png to be served');
    assert.match(icon192.headers.get('content-type') || '', /image\/png/i);

    // 2. Verify PWA Service Worker registers on production build
    const swState = await page.evaluate(async () => {
      if (!('serviceWorker' in navigator)) return 'unsupported';
      const reg = await navigator.serviceWorker.ready;
      return reg?.active?.state || 'pending';
    });
    assert.ok(
      ['activated', 'activating', 'installed', 'unsupported'].includes(swState),
      `Unexpected SW state: ${swState}`,
    );

    // 3. Submit real search matching instant answer + uploaded document
    const searchInput = page.locator('input[aria-label="Search query"]');
    await searchInput.fill('bm25');
    await searchInput.press('Enter');
    await page.waitForSelector('text=BM25 Retrieval Playbook', { timeout: 10000 });

    // Expand ranking explanation
    await page.getByRole('button', { name: /why ranked/i }).first().click();
    await page.getByLabel('Normalized signal bars').waitFor({ state: 'visible', timeout: 5000 });

    // 4. Verify Code vertical surfaces the uploaded Markdown code block
    await page.getByRole('tab', { name: 'Code' }).click();
    await page.waitForSelector('text=compute_bm25', { timeout: 10000 });

    // 5. Switch to All & verify Private Search Mode uses POST + no-store + clean URL
    await page.getByRole('tab', { name: 'All' }).click();
    await page.getByRole('button', { name: /^Private$/i }).click();
    await page.getByText(/Private Search Mode enabled/i).waitFor({ state: 'visible', timeout: 5000 });

    const suggestCallsInPrivate = [];
    const onReq = (req) => {
      if (req.url().includes('/api/v1/suggest')) suggestCallsInPrivate.push(req.url());
    };
    page.on('request', onReq);
    let postCacheControl = '';
    const postPromise = page.waitForResponse(
      (res) => res.url().includes('/api/v1/search') && res.request().method() === 'POST',
    );
    await searchInput.fill('2+3*10');
    await page.waitForTimeout(250);
    await searchInput.press('Enter');
    const postRes = await postPromise;
    page.off('request', onReq);
    assert.equal(
      suggestCallsInPrivate.length,
      0,
      `Private mode leaked /suggest requests: ${suggestCallsInPrivate.join(', ')}`,
    );
    postCacheControl = postRes.headers()['cache-control'] || '';
    assert.match(postCacheControl, /no-store/i, `Expected no-store header, got: ${postCacheControl}`);
    await page.getByText('32', { exact: true }).waitFor({ state: 'visible', timeout: 5000 });
    assert.equal(new URL(page.url()).search, '', 'Private search must not mutate URL query params');

    // 6. Verify Advanced Search modal & Workspace modal open cleanly
    await page.getByRole('button', { name: 'Advanced' }).click();
    await page.waitForSelector('text=Advanced Search & Query Grammar', { timeout: 5000 });
    await page.getByLabel('Close advanced search').click();

    await page.getByRole('button', { name: /workspace/i }).click();
    await page.waitForSelector('text=Research Workspace & Sources', { timeout: 5000 });
    await page.getByLabel('Close workspace').click();

    // 7. Verify Admin Drawer handles unauthenticated state without crashing
    await page.getByRole('button', { name: /crawl & index/i }).click();
    await page.waitForSelector('text=Crawler & Index Operations', { timeout: 5000 });
    await page.getByLabel('Close operations drawer').click();

    // 7b. Verify Keyboard Shortcuts & About modal opens via footer button
    await page.getByRole('button', { name: /Shortcuts/i }).click();
    await page.waitForSelector('text=Keyboard Shortcuts & About', { timeout: 5000 });
    await page.getByLabel('Close shortcuts').click();

    // 8. Verify mobile 390x844 viewport has no horizontal overflow
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth + 1,
    );
    assert.equal(hasOverflow, false, 'Mobile 390x844 viewport must not overflow horizontally');
    await page.getByLabel('Open menu').click();
    await page.getByRole('dialog', { name: 'Navigation menu' }).waitFor({ state: 'visible' });
    await page.getByLabel('Close navigation menu').click();

    // 9. Clean up uploaded test doc via authenticated DELETE if token provided
    if (ADMIN_TOKEN) {
      const delRes = await fetch(`${BASE_URL}/api/v1/documents/${docId}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${ADMIN_TOKEN}` },
      });
      assert.equal(delRes.status, 204, `Expected 204 deleting doc ${docId}, got ${delRes.status}`);
    }

    assert.equal(pageErrors.length, 0, `Uncaught page errors: ${pageErrors.join(' | ')}`);
    assert.equal(consoleErrors.length, 0, `Console errors: ${consoleErrors.join(' | ')}`);
    console.log(`E2E_BROWSER_PASS (docId=${docId}, sw=${swState})`);
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('E2E_BROWSER_FAIL:', err);
  process.exit(1);
});
