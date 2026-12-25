import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const extDir = path.join(repoRoot, 'extension');
const manifest = JSON.parse(fs.readFileSync(path.join(extDir, 'manifest.json'), 'utf8'));

if (manifest.manifest_version !== 3) {
  throw new Error('Extension manifest_version must be 3');
}
if (!manifest.browser_specific_settings?.gecko?.id) {
  throw new Error('Extension must declare Firefox Gecko ID');
}
if (!manifest.omnibox?.keyword) {
  throw new Error('Extension must declare omnibox keyword');
}
if (!manifest.background?.service_worker || !Array.isArray(manifest.background?.scripts)) {
  throw new Error('Extension background must declare both service_worker and scripts');
}
const requiredFiles = [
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
for (const jsFile of ['popup.js', 'options.js', 'background.js']) {
  const src = fs.readFileSync(path.join(extDir, jsFile), 'utf8');
  if (src.includes('innerHTML')) {
    throw new Error(`${jsFile} must not use innerHTML`);
  }
  new vm.Script(src, { filename: jsFile });
}
const swSrc = fs.readFileSync(path.join(repoRoot, 'frontend/public/sw.js'), 'utf8');
new vm.Script(swSrc, { filename: 'sw.js' });
console.log('EXTENSION_AND_SW_VALID_OK');
