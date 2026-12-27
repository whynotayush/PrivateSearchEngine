import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..');
const pyproject = fs.readFileSync(path.join(root, 'backend', 'pyproject.toml'), 'utf8');
const expectedVersion = pyproject.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
if (!expectedVersion) {
  throw new Error('Could not read backend version from backend/pyproject.toml');
}

const confPath = path.join(root, 'src-tauri', 'tauri.conf.json');
const conf = JSON.parse(fs.readFileSync(confPath, 'utf8'));
if (conf.version !== expectedVersion) {
  throw new Error(`tauri.conf.json version (${conf.version}) != backend (${expectedVersion})`);
}
const csp = conf.app?.security?.csp || '';
if (!csp.includes("default-src 'self'") || !csp.includes("object-src 'none'")) {
  throw new Error('tauri.conf.json CSP missing strict default-src/object-src rules');
}
if (conf.app?.security?.dangerousDisableAssetCspModification) {
  throw new Error('dangerousDisableAssetCspModification must not be enabled');
}

const cargo = fs.readFileSync(path.join(root, 'src-tauri', 'Cargo.toml'), 'utf8');
const cargoVersion = cargo.match(/^version\s*=\s*"([^"]+)"/m)?.[1];
if (cargoVersion !== expectedVersion) {
  throw new Error(`Cargo.toml version (${cargoVersion}) != backend (${expectedVersion})`);
}

const capPath = path.join(root, 'src-tauri', 'capabilities', 'default.json');
const cap = JSON.parse(fs.readFileSync(capPath, 'utf8'));
const perms = cap.permissions || [];
if (!Array.isArray(perms) || perms.some((p) => String(p).includes('shell:allow-execute'))) {
  throw new Error('Unsafe shell execution permission detected in Tauri capability');
}
if (perms.some((p) => String(p).includes('fs:allow-read-all'))) {
  throw new Error('Overbroad fs permission detected in Tauri capability');
}

console.log(`TAURI_CONFIG_VALID_OK (v${expectedVersion})`);
