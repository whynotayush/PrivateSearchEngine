# Private Search Engine — Android App

Clean-room, zero-tracker Kotlin Android shell (`io.github.whynotayush.privatesearch`) that bundles the compiled React UI offline in `assets/web/` and lets you connect to any self-hosted Private Search Engine instance.

## Privacy & Security Guarantees

- Only requests `android.permission.INTERNET` (zero location, camera, microphone, storage, or analytics permissions).
- `android:allowBackup="false"` and explicit `data_extraction_rules.xml` exclusions keep saved server URLs and WebView data off cloud backups.
- Strict `network_security_config.xml`: cleartext HTTP is blocked globally and permitted only for `localhost`, `127.0.0.1`, and `10.0.2.2`. Remote servers must use HTTPS.
- `allowFileAccess=false`, `allowContentAccess=false`, `MIXED_CONTENT_NEVER_ALLOW`, and strict Content-Security-Policy headers on bundled assets.
- Off-origin `http://`/`https://` links open in your external browser; `javascript:`, `file:`, `content:`, and `intent:` navigations are blocked.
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
