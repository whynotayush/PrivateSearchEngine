# Cross-Device PWA & Browser Extension Guide (`v0.5.0`)

Private Search Engine ships two zero-tracking cross-device clients alongside its web UI:

1. **Installable Offline-Capable PWA** (`frontend/public/manifest.webmanifest`, `frontend/public/sw.js`) for Android, iOS, Windows, macOS, and Linux.
2. **Clean-Room Cross-Browser MV3 WebExtension** (`extension/`) compatible with **Firefox 121+** and **Chromium 121+** (Chrome, Edge, Brave, Vivaldi).

---

## 1. Installable Offline-Capable PWA

- **Service Worker (`pse-static-v5`, `pse-search-v5`)**:
  - Precaches the app shell (`/`, `/index.html`, `/icon.svg`, `/manifest.webmanifest`).
  - Uses network-first caching for public `GET /api/v1/search` requests, falling back to cached results with response header `X-PSE-Cache: offline` when disconnected.
  - **Never caches** administrative, crawl, index, ranking, metrics, audit, or embedding routes.
  - Emits a `pse-sw-update` window event when a newer Service Worker finishes installing while an older controller is active so the UI shows a non-intrusive **Reload** banner.
- **Privacy Controls**:
  - Open **Settings → Clear Offline Cache** to inspect the cached query count and wipe every `pse-search-*` cache immediately.
- **OS Integration**:
  - App shortcuts (`Search`, `Hybrid`) and Android `share_target` (`GET /?q=...`).
  - Apple mobile web app meta tags for iOS Home Screen installation.

---

## 2. Clean-Room MV3 WebExtension (`extension/`)

All code in `extension/` is original clean-room JavaScript/HTML/CSS using strict `textContent` DOM APIs (zero `innerHTML`, zero third-party SDKs, zero external telemetry).

### Features
- **Toolbar Popup (`popup.html` / `popup.js`)**: Instant search with local `!bang` selector (`!kw`, `!hyb`, `!sem`, `!date`, `!strict`), Instant Answer display, and safe `http(s)` result links.
- **Address-Bar Omnibox (`pse <query>`)**: Type `pse` + `Tab`/`Space` + query in Firefox or Chromium to jump straight to your self-hosted instance.
- **Right-Click Context Menus (`background.js`)**:
  - **Search selected text** with Private Search Engine in a new tab.
  - **Queue page / link URL for crawl** using an optional **scoped `crawl`-only API key** stored locally in `browser.storage.local` / `chrome.storage.local` (`POST /api/v1/crawl/jobs` with `run_immediately: false`). Never store an `admin` key in the extension.
- **Cross-Browser Background Compatibility**:
  - Declares both `background.scripts` (Firefox 121+ Event Pages) and `background.service_worker` (Chromium 121+ Service Workers) in a single `manifest.json`.
- **Self-Hosted HTTPS Hosts**:
  - Default `host_permissions` only cover `http://127.0.0.1/*` and `http://localhost/*`. For a remote HTTPS self-hosted instance, add your origin to `host_permissions` before packaging.

### Validation & Packaging
```bash
node scripts/validate_extension.mjs
python3 scripts/package_extension.py
```
Outputs deterministic archives into `dist/`:
- `dist/private-search-companion-0.5.0-chromium.zip`
- `dist/private-search-companion-0.5.0-firefox.xpi`
