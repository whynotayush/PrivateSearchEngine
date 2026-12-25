# Private Search Engine Companion Extension (MV3)

Clean-room original Manifest V3 browser extension for **Firefox 121+** and **Chromium 121+**.

## Capabilities (`v0.5.0`)
- Popup search with local `!bang` selector (`!kw`, `!hyb`, `!sem`, `!date`, `!strict`) and Instant Answer card.
- Address-bar **Omnibox** keyword: type `pse <query>`.
- Right-click **context menus**:
  - Search selected text with your Private Search Engine instance.
  - Queue a page or link URL to crawl using an optional **`crawl`-scoped API key** (never use an `admin` key).
- Strict DOM `textContent` rendering (zero `innerHTML`) and zero external telemetry.
- Original PNG icons generated in `extension/icons/` (`16`, `48`, `128`).

## Load Locally
- **Chromium**: Open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and select `extension/`.
- **Firefox 121+**: Open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on…**, and choose `extension/manifest.json`.

## Remote HTTPS Self-Hosted Instance
By default `host_permissions` only allow `http://127.0.0.1/*` and `http://localhost/*`. Add your private instance origin (for example `"https://search.example.internal/*"`) to `extension/manifest.json` before packaging.

## Validate & Package
```bash
node scripts/validate_extension.mjs
python3 scripts/package_extension.py
```
