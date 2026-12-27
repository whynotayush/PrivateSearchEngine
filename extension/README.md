# Private Search Engine Companion Extension (v1.1.0)

Created by **Ayush Anshuman Rout** ([@whynotayush](https://github.com/whynotayush)).

Clean-room cross-browser **Manifest V3** extension supporting **Firefox 121+** and **Chromium 121+**.

## Features
- Toolbar popup (`Alt+Shift+P`) with bang shortcuts (`!kw`, `!hyb`, `!sem`, `!date`, `!strict`), vertical selector (`All`, `Web`, `News`, `Documents`, `Tech Docs`, `Code`, `Images`), **Private POST** mode toggle, `AbortController` cancellation, `did_you_mean` suggestions, and local instant answers.
- Address-bar omnibox keyword: `pse <query>`.
- Context menu actions: search selected text, or queue a page URL for crawling using an optional **crawl-scoped** API key (never use an admin key).
- Explicit MV3 `content_security_policy`, zero inline styles, zero third-party requests, and minimal default host permissions (`http://127.0.0.1/*`, `http://localhost/*`) with optional host permission prompts for remote HTTPS instances (including during Connection Test).

## Packaging
Run `python3 scripts/package_extension.py` to generate deterministic Chromium `.zip`, Firefox `.xpi`, and `SHA256SUMS.txt` under `dist/`.
