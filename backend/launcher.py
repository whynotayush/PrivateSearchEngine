"""Standalone Desktop Sidecar launcher (bundled via PyInstaller into Tauri v2 apps).

Starts FastAPI + embedded durable worker + optional built frontend static files on loopback
so double-clicking the desktop installer works immediately with zero Python or Docker install.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import secrets
import sys
from pathlib import Path

import uvicorn
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles


def _default_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return (base / "PrivateSearchEngine").resolve()


def _ensure_admin_key(data_dir: Path) -> str:
    env_key = os.environ.get("PSE_ADMIN_API_KEY", "").strip()
    if env_key:
        return env_key
    key_file = data_dir / "desktop_admin.key"
    if key_file.is_file():
        saved = key_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    generated = secrets.token_urlsafe(32)
    key_file.write_text(generated + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        key_file.chmod(0o600)
    return generated


def main() -> None:
    parser = argparse.ArgumentParser(description="Private Search Engine Desktop Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18421)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--static-dir", type=Path, default=None)
    args = parser.parse_args()

    data_dir = (args.data_dir or _default_data_dir()).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "private_search.db"
    admin_key = _ensure_admin_key(data_dir)

    os.environ.setdefault("PSE_HOST", args.host)
    os.environ.setdefault("PSE_PORT", str(args.port))
    os.environ.setdefault("PSE_DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    os.environ.setdefault("PSE_AUTO_CREATE_SCHEMA", "true")
    os.environ.setdefault("PSE_EMBEDDED_WORKER_ENABLED", "true")
    os.environ.setdefault("PSE_DEPLOYMENT_MODE", "local")
    os.environ.setdefault("PSE_ADMIN_API_KEY", admin_key)
    os.environ.setdefault(
        "PSE_ALLOWED_ORIGINS",
        f'["http://{args.host}:{args.port}","tauri://localhost","http://tauri.localhost"]',
    )

    from app.config import Settings
    from app.main import create_app

    app = create_app(Settings())

    # Strict loopback Host & Origin guard to prevent DNS rebinding / cross-tab CSRF.
    expected_host = f"{args.host}:{args.port}"
    allowed_origins = {f"http://{expected_host}", "tauri://localhost", "http://tauri.localhost"}

    @app.middleware("http")
    async def loopback_origin_guard(request: Request, call_next):
        host_hdr = request.headers.get("host", "")
        if host_hdr and host_hdr not in {expected_host, args.host, f"localhost:{args.port}"}:
            return JSONResponse(status_code=403, content={"detail": "Invalid Host header."})
        origin_hdr = request.headers.get("origin")
        if origin_hdr and origin_hdr not in allowed_origins:
            return JSONResponse(status_code=403, content={"detail": "Cross-origin rejected."})
        return await call_next(request)

    # Serve bundled React SPA from same origin when static_dir exists (zero CORS issues)
    static_dir = args.static_dir
    if static_dir is None:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            cand = Path(meipass) / "web"
            if cand.is_dir():
                static_dir = cand
    if static_dir is not None and static_dir.is_dir():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        index_file = static_dir / "index.html"

        root_resolved = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = (root_resolved / full_path).resolve()
            if candidate.is_relative_to(root_resolved) and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
