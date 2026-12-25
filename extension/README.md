# Private Search Engine — Cross-Browser Companion Extension (MV3)

Clean-room original WebExtension compatible with **Firefox 121+** and **Chromium** (Chrome, Edge, Brave).

- Uses strict DOM `textContent` rendering (zero `innerHTML`).
- Only contacts your configured self-hosted `Private Search Engine` origin (default `http://127.0.0.1:4173`).
- Supports quick local bang modes (`!kw`, `!hyb`, `!sem`, `!date`) and displays Instant Answers inline.

## Load Temporarily in Firefox
1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…**.
3. Select `extension/manifest.json`.

## Load Unpacked in Chrome / Edge / Brave
1. Open `chrome://extensions`.
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension/` folder.
