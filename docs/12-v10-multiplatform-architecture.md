# v1.0.0 Multi-Platform Architecture & Releases

`v1.0.0` promotes **Private Search Engine** from a self-hosted server project to a zero-compromise multi-device search platform with zero external search APIs and strict privacy-by-default settings.

## Release Artifacts

| Platform | Artifact | Runtime Architecture |
|---|---|---|
| Android (API 26–35) | `PrivateSearchEngine-1.0.0-android.apk` | Dual-mode: built-in on-device SQLite FTS5 (`LocalSearchEngine.kt`) + loopback-only `127.0.0.1:0` server (`LocalLoopbackServer.kt`), or optional remote server URL |
| Windows (x64) | `.exe` (NSIS) & `.msi` | Tauri v2 desktop shell + bundled PyInstaller `pse-backend.exe` sidecar (no Python or Docker required) |
| macOS (Apple Silicon) | `.dmg` | Tauri v2 desktop shell + bundled PyInstaller `pse-backend` sidecar |
| Linux (x64) | `.AppImage` & `.deb` | Tauri v2 desktop shell + bundled PyInstaller `pse-backend` sidecar |
| Chromium / Firefox | `.zip` / `.xpi` | Clean-room MV3 companion extension (`v1.0.0`, omnibox `pse`, `Alt+Shift+P`, private POST toggle) |
| Supply Chain | `sbom-cyclonedx-1.5.json`, `SHA256SUMS.txt` | CycloneDX 1.5 SBOM + unified SHA-256 verification sums |

## Privacy & Security Guarantees

- **Zero external search APIs & zero telemetry** across Web, PWA, Extension, Android, and Desktop.
- **All privacy-risky features default OFF**: `store_search_history=false`, `offline_cache_enabled=false`, `allow_external_image_previews=false`, `allow_image_proxy=false`, `federation_enabled=false`, `otel_enabled=false`.
- **Private Mode hardening**: `POST /api/v1/search` skips federation merges when `private_mode=true`; `SearchBar` suppresses `GET /api/v1/suggest` requests in Private Mode.
- **Local loopback isolation**:
  - Android `LocalLoopbackServer` binds strictly to `127.0.0.1:0`, rejects unexpected `Host` or cross-origin `Origin` headers, and stops cleanly on `onDestroy()`.
  - Desktop `backend/launcher.py` binds strictly to `127.0.0.1:<free-port>`, validates loopback `Host`/`Origin` headers, stores SQLite data in OS app-data directories, writes a `0600` per-user admin key, and injects that token only inside the native Tauri WebView via `initialization_script`.

## First-Run Onboarding

When the corpus is empty (`indexed_documents === 0`), the UI displays `OnboardingCard` with:
1. **Load Starter Pack** (`POST /api/v1/ingest/starter-pack`): indexes 6 local Markdown/Python reference docs in one click.
2. **Upload Local Files**: drag-and-drop or file picker (`ACTION_OPEN_DOCUMENT` on Android).
3. **Crawl a Website**: opens the Crawl & Index drawer (or runs SSRF-guarded on-device public-URL indexing on Android Standalone mode).

## Verification Gates

- Backend: `ruff format --check`, `ruff check`, `mypy app`, `pytest` (100+ tests), `alembic` upgrade/downgrade roundtrip, `benchmarks/quality_lab.py --check-regression` (`clustering_eval`: `purity = 1.0`, `pair_f1 = 1.0`, `collapsed_count = 2.0`).
- Frontend: `prettier`, `eslint`, `tsc -b --noEmit`, `vitest run` (16 unit tests), `vite build`, Playwright Chromium E2E (including Private Mode zero-`/suggest`, `/icon-192.png`, and `390×844` mobile overflow check).
- Multi-platform validators: `validate_android_project.mjs`, `validate_tauri_config.mjs`, `validate_extension.mjs`.
- GitHub Actions: full CI matrix (`backend`, `frontend`, `e2e-browser`, `android-apk`, `helm-lint`, `postgres-redis-integration`, `secret-scan`, `docker`) + `Desktop Build (Tauri v2)` matrix (`ubuntu-latest`, `windows-latest`, `macos-latest`) with PyInstaller sidecar smoke tests.
