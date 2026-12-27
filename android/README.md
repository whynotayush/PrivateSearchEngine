# Private Search Engine — Android App (v1.1.0)

Created by **Ayush Anshuman Rout** ([@whynotayush](https://github.com/whynotayush)).

Clean-room, zero-tracker Kotlin Android app (`io.github.whynotayush.privatesearch`) featuring **dual-mode operation**:

1. **Standalone On-Device Mode (default)**: Runs a built-in SQLite `FTS5` search engine (`LocalSearchEngine.kt`, automatic `FTS4`/`LIKE` fallback) behind a loopback-only `127.0.0.1:0` server (`LocalLoopbackServer.kt`) serving the compiled React SPA offline — zero remote server required.
2. **Self-Hosted Server Mode**: Tap **Mode** in the top bar and enter any HTTPS Private Search Engine URL (direct same-origin mode or API shell mode).

## Capabilities

- Real SQLite `FTS5`/`FTS4` `MATCH` candidate retrieval with sanitized quoted terms and BM25F-weighted scoring.
- One-click **Starter Pack** (6 local Markdown & Python reference docs), **Upload Local Files** (`ACTION_OPEN_DOCUMENT`), and **SSRF-guarded public URL crawling** with `robots.txt` check and up to 3 validated redirect hops.
- Instant answers (calculator, percentages, hex↔RGB↔HSL color converter, Unix timestamps, date math, UUID, SHA-256, HTTP status codes, IPv4 CIDR subnets).
- Bookmarks, JSON/CSV export, adaptive launcher icon (`mipmap-anydpi-v26`), app shortcuts (`shortcuts.xml`), `ACTION_PROCESS_TEXT` ("Search with Private Search"), and `ACTION_SEND` (index shared URLs or search shared text).

## Privacy & Security Guarantees

- Requests only `android.permission.INTERNET` (zero location, camera, microphone, storage, or analytics permissions).
- `android:allowBackup="false"` and explicit `data_extraction_rules.xml` exclusions.
- Strict `network_security_config.xml`: cleartext HTTP blocked globally except `localhost`, `127.0.0.1`, and `10.0.2.2`.
- Loopback server enforces exact `Host == 127.0.0.1:<port>` and rejects cross-origin `Origin` headers.
- `allowFileAccess=false`, `allowContentAccess=false`, `MIXED_CONTENT_NEVER_ALLOW`, `setGeolocationEnabled(false)`, and strict CSP headers.
- Zero third-party runtime SDKs or trackers.

## Building Locally (JDK 17+ & Android SDK 35)

```bash
cd frontend && pnpm build
rm -rf ../android/app/src/main/assets/web
mkdir -p ../android/app/src/main/assets/web
cp -r dist/* ../android/app/src/main/assets/web/

cd ../android
gradle assembleRelease
# Output: app/build/outputs/apk/release/app-release.apk
```

For production signing, export `PSE_KEYSTORE_PATH`, `PSE_KEYSTORE_PASSWORD`, `PSE_KEY_ALIAS`, and `PSE_KEY_PASSWORD` before running `gradle assembleRelease`.
