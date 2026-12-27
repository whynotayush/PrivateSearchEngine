import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..');
const pyproject = fs.readFileSync(path.join(root, 'backend', 'pyproject.toml'), 'utf8');
const expectedVersion = pyproject.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
if (!expectedVersion) {
  throw new Error('Could not read backend version from backend/pyproject.toml');
}

const gradle = fs.readFileSync(path.join(root, 'android', 'app', 'build.gradle.kts'), 'utf8');
const versionName = gradle.match(/versionName\s*=\s*"([^"]+)"/)?.[1];
if (versionName !== expectedVersion) {
  throw new Error(`Android versionName (${versionName}) != backend (${expectedVersion})`);
}
if (!/isDebuggable\s*=\s*false/.test(gradle)) {
  throw new Error('Android release buildType must explicitly set isDebuggable = false');
}

const manifest = fs.readFileSync(
  path.join(root, 'android', 'app', 'src', 'main', 'AndroidManifest.xml'),
  'utf8',
);
if (!manifest.includes('android:allowBackup="false"')) {
  throw new Error('AndroidManifest.xml must set android:allowBackup="false"');
}
if (!manifest.includes('android:usesCleartextTraffic="false"')) {
  throw new Error('AndroidManifest.xml must set android:usesCleartextTraffic="false"');
}
const permissions = [...manifest.matchAll(/uses-permission[^>]*android:name="([^"]+)"/g)].map(
  (m) => m[1],
);
if (permissions.length !== 1 || permissions[0] !== 'android.permission.INTERNET') {
  throw new Error(`Unexpected Android permissions: ${permissions.join(', ')}`);
}

const netSec = fs.readFileSync(
  path.join(root, 'android', 'app', 'src', 'main', 'res', 'xml', 'network_security_config.xml'),
  'utf8',
);
if (!netSec.includes('base-config cleartextTrafficPermitted="false"')) {
  throw new Error('network_security_config.xml must disallow cleartext traffic globally');
}

const activity = fs.readFileSync(
  path.join(
    root,
    'android',
    'app',
    'src',
    'main',
    'java',
    'io',
    'github',
    'whynotayush',
    'privatesearch',
    'MainActivity.kt',
  ),
  'utf8',
);
for (const required of [
  'allowFileAccess = false',
  'allowContentAccess = false',
  'MIXED_CONTENT_NEVER_ALLOW',
  'setGeolocationEnabled(false)',
  'request?.deny()',
]) {
  if (!activity.includes(required)) {
    throw new Error(`MainActivity.kt missing security hardening: ${required}`);
  }
}

for (const requiredFile of ['LocalSearchEngine.kt', 'LocalLoopbackServer.kt']) {
  const full = path.join(
    root,
    'android',
    'app',
    'src',
    'main',
    'java',
    'io',
    'github',
    'whynotayush',
    'privatesearch',
    requiredFile,
  );
  if (!fs.existsSync(full)) {
    throw new Error(`Missing Android dual-mode source file: ${requiredFile}`);
  }
}

console.log(`ANDROID_PROJECT_VALID_OK (v${expectedVersion})`);
