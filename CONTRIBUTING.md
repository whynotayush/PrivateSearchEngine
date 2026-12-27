# Contributing to Private Search Engine

Thank you for contributing to Private Search Engine, created and maintained by **Ayush Anshuman Rout** ([@whynotayush](https://github.com/whynotayush)).

## Engineering Standards

- **Privacy & Security First**: Never introduce telemetry, external search provider proxies, hardcoded secrets, or SSRF/XSS bypasses.
- **No Fake Behavior**: Never add stubbed/hardcoded search results or skip failing tests.
- **Backend Quality**:
  - Python 3.12+ with strict type annotations (`mypy` strict mode).
  - Lint and format with `ruff check` and `ruff format --check`.
  - Add unit, integration, or security tests under `backend/tests/` for every behavioral change.
- **Frontend Quality**:
  - React + TypeScript strict mode (`tsc --noEmit`).
  - Lint and format with `eslint` and `prettier --check`.
  - Maintain WCAG 2.2 AA accessibility and test UI logic/components with `vitest`.

## Local Development Workflow

1. Copy `.env.example` to `.env` and set a strong `PSE_ADMIN_API_KEY`.
2. Backend setup:
   ```bash
   cd backend
   source .venv/bin/activate
   alembic upgrade head
   uvicorn app.main:app --reload
   ```
3. Frontend setup:
   ```bash
   cd frontend
   pnpm install
   pnpm dev
   ```
4. Run all verification checks before opening a PR:
   ```bash
   # Backend
   cd backend && .venv/bin/ruff check . && .venv/bin/mypy app && .venv/bin/pytest
   # Frontend
   cd frontend && pnpm lint && pnpm typecheck && pnpm test && pnpm build
   ```
