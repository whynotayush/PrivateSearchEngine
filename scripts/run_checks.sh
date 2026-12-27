#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUFF_BIN="$ROOT_DIR/backend/.venv/bin/ruff"
if [ ! -x "$RUFF_BIN" ]; then
  RUFF_BIN="$(command -v ruff)"
fi
PY_BIN="$ROOT_DIR/backend/.venv/bin/python"
if [ ! -x "$PY_BIN" ]; then
  PY_BIN="$(command -v python3)"
fi
MIGRATE_DB="$(mktemp "${TMPDIR:-/tmp}/pse_migrate_XXXXXX.db")"
trap 'rm -f "$MIGRATE_DB" "$MIGRATE_DB-wal" "$MIGRATE_DB-shm"' EXIT

echo "=== Backend checks ==="
cd "$ROOT_DIR/backend"
"$RUFF_BIN" check --config pyproject.toml app tests ../benchmarks
"$RUFF_BIN" format --check --config pyproject.toml app tests ../benchmarks
"$PY_BIN" -m mypy app
PSE_DATABASE_URL="sqlite:///$MIGRATE_DB" "$PY_BIN" -m alembic upgrade head
PSE_DATABASE_URL="sqlite:///$MIGRATE_DB" "$PY_BIN" -m alembic downgrade 0005_v06_platform_upgrade
PSE_DATABASE_URL="sqlite:///$MIGRATE_DB" "$PY_BIN" -m alembic downgrade 0004_v04_rbac_and_queue
PSE_DATABASE_URL="sqlite:///$MIGRATE_DB" "$PY_BIN" -m alembic upgrade head
"$PY_BIN" -m pytest -v
"$PY_BIN" ../benchmarks/quality_lab.py --check-regression

echo "=== Frontend, extension, Android & Tauri checks ==="
cd "$ROOT_DIR/frontend"
pnpm lint
pnpm format:check
pnpm typecheck
pnpm test
pnpm build
node ../scripts/validate_extension.mjs
node ../scripts/validate_android_project.mjs
node ../scripts/validate_tauri_config.mjs
"$PY_BIN" ../scripts/package_extension.py
"$PY_BIN" ../scripts/generate_sbom.py

echo "All checks passed."
