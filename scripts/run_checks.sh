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
"$RUFF_BIN" check app tests ../benchmarks
"$RUFF_BIN" format --check app tests ../benchmarks
"$PY_BIN" -m mypy app
PSE_DATABASE_URL="sqlite:///$MIGRATE_DB" "$PY_BIN" -m alembic upgrade head
"$PY_BIN" -m pytest -v

echo "=== Frontend checks ==="
cd "$ROOT_DIR/frontend"
pnpm lint
pnpm format:check
pnpm typecheck
pnpm test
pnpm build

echo "All checks passed."
