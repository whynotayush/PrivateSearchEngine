# v1.1.0 No-Compromise Audit, Attribution & Upgrades

**Author**: Ayush Anshuman Rout ([@whynotayush](https://github.com/whynotayush))  
**Repository**: https://github.com/whynotayush/PrivateSearchEngine

## Audit Summary (from `v1.0.0` · `main` at `4db14f4`)

1. **Attribution Gap**: `Ayush Anshuman Rout` did not appear in package manifests, OpenAPI metadata, UI footers, browser extension UI, Android dialogs, Helm chart, or citation metadata.
2. **Android FTS5 Query Gap**: `LocalSearchEngine.kt` created and synced `documents_fts` (FTS5/FTS4) on writes, but `loadCandidateRows()` scanned the `documents` table directly instead of executing `MATCH`. `statsJson()` also assumed FTS count matched `documents` row count.
3. **Android Redirect & Robots Gap**: `fetchAndIndexPublicUrl()` rejected `301`/`302` redirects outright and did not check `robots.txt`.
4. **Desktop Diagnostics & macOS `.dmg`**: `src-tauri/src/main.rs` redirected sidecar stderr to `Stdio::null()`. `macos-latest` arm64 runners were cancelled twice by GitHub capacity constraints (`52109204263`, `52111409283`); switched to active `macos-15-intel`.
5. **Documentation & UX Polish**: `README.md` still displayed old `v0.7.0` clustering figures (`pair_f1 = 0.0`, `collapsed_count = 0.0`) and WebView-shell descriptions. `App.tsx` lacked a footer/credits bar, `?` keyboard-shortcuts modal, and `Copy link` button on result cards.

## Implemented Fixes

- **Credits Everywhere** (preserving `LICENSE-MIT` and `LICENSE-APACHE` untouched, email kept private): `CITATION.cff`, `pyproject.toml`, `config.py`, `health.py`, `main.py` OpenAPI, `frontend/package.json`, `Footer.tsx`, `ShortcutsModal.tsx`, `extension/`, `src-tauri/`, `android/`, `Chart.yaml`, `README.md`, `CONTRIBUTING.md`, `SECURITY.md`.
- **Android `LocalSearchEngine.kt` (`1.1.0`, `versionCode = 11`)**: Sanitized quoted FTS5/FTS4 `MATCH` retrieval with graceful fallback, real `ftsIndexedCount()`, `robots.txt` Allow/Disallow evaluation, and SSRF-checked redirect following (up to 3 hops).
- **Desktop (`src-tauri/`)**: Appends sidecar stderr to `<app_data_dir>/sidecar.log`; macOS Intel `.dmg` build enabled via `macos-15-intel` alongside Windows `.exe`/`.msi` and Linux `.AppImage`/`.deb`.
- **Frontend & E2E**: `Footer.tsx`, `ShortcutsModal.tsx` (`?` key), `Copy link` in `ResultCard.tsx`, `v11.test.tsx`, and updated `frontend/e2e/run_e2e.mjs`.
