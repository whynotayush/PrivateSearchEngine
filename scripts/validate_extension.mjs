import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const extDir = path.join(repoRoot, 'extension');
const manifest = JSON.parse(fs.readFileSync(path.join(extDir, 'manifest.json'), 'utf8'));
const frontendPkg = JSON.parse(fs.readFileSync(path.join(repoRoot, 'frontend/package.json'), 'utf8'));
const pyprojectSrc = fs.readFileSync(path.join(repoRoot, 'backend/pyproject.toml'), 'utf8');
const pyVersionMatch = pyprojectSrc.match(/^version\s*=\s*"([^"]+)"/m);

if (manifest.manifest_version !== 3) {
  throw new Error('Extension manifest_version must be 3');
}
if (manifest.version !== frontendPkg.version) {
  throw new Error(`Extension version (${manifest.version}) != frontend (${frontendPkg.version})`);
}
if (pyVersionMatch && manifest.version !== pyVersionMatch[1]) {
  throw new Error(`Extension version (${manifest.version}) != backend (${pyVersionMatch[1]})`);
}
if (!manifest.browser_specific_settings?.gecko?.id) {
  throw new Error('Extension must declare Firefox Gecko ID');
}
if (!manifest.omnibox?.keyword) {
  throw new Error('Extension must declare omnibox keyword');
}
if (!manifest.content_security_policy?.extension_pages) {
  throw new Error('Extension must declare explicit MV3 content_security_policy.extension_pages');
}
if (!manifest.commands?._execute_action) {
  throw new Error('Extension must declare _execute_action keyboard command');
}
if (!manifest.background?.service_worker || !Array.isArray(manifest.background?.scripts)) {
  throw new Error('Extension background must declare both service_worker and scripts');
}
if (!manifest.background.scripts.includes('shared.js')) {
  throw new Error('Extension background.scripts must include shared.js for Firefox MV3');
}
const requiredFiles = [
  'shared.js',
  'popup.html',
  'popup.css',
  'popup.js',
  'options.html',
  'options.js',
  'background.js',
  'icons/icon-16.png',
  'icons/icon-48.png',
  'icons/icon-128.png',
];
for (const file of requiredFiles) {
  const full = path.join(extDir, file);
  if (!fs.existsSync(full)) {
    throw new Error(`Missing extension file: ${file}`);
  }
}
const forbiddenPatterns = [
  { label: 'innerHTML', re: /\binnerHTML\b/ },
  { label: 'outerHTML', re: /\bouterHTML\b/ },
  { label: 'insertAdjacentHTML', re: /\binsertAdjacentHTML\b/ },
  { label: 'eval(', re: /\beval\s*\(/ },
  { label: 'new Function(', re: /\bnew\s+Function\s*\(/ },
];
for (const jsFile of ['shared.js', 'popup.js', 'options.js', 'background.js']) {
  const src = fs.readFileSync(path.join(extDir, jsFile), 'utf8');
  for (const pat of forbiddenPatterns) {
    if (pat.re.test(src)) {
      throw new Error(`${jsFile} must not use ${pat.label}`);
    }
  }
  new vm.Script(src, { filename: jsFile });
}
const optionsHtml = fs.readFileSync(path.join(extDir, 'options.html'), 'utf8');
if (/\bstyle="/i.test(optionsHtml)) {
  throw new Error('options.html must not contain inline style attributes');
}
const popupHtml = fs.readFileSync(path.join(extDir, 'popup.html'), 'utf8');
if (!popupHtml.includes('!strict') || !popupHtml.includes('private-toggle')) {
  throw new Error('popup.html must offer !strict bang shortcut and Private POST toggle');
}
const swSrc = fs.readFileSync(path.join(repoRoot, 'frontend/public/sw.js'), 'utf8');
new vm.Script(swSrc, { filename: 'sw.js' });
if (
  !swSrc.includes('no-store') ||
  !swSrc.includes('pse-search-v8') ||
  !swSrc.includes('pse-sw-prefs') ||
  !swSrc.includes('GET_CACHE_STATS') ||
  !swSrc.includes('/api/v1/federation')
) {
  throw new Error(
    'sw.js must honor no-store, v8 cache, IDB persistence, GET_CACHE_STATS, and skip federation',
  );
}
console.log('EXTENSION_AND_SW_VALID_OK');
