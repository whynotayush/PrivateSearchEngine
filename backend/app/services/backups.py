"""Unified backup engine (SQLite online backup, PG pg_dump/pg_restore, optional S3)."""

from __future__ import annotations

import hashlib
import importlib
import os
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from app.config import Settings
from app.database.postgres_schema import detect_db_dialect


class BackupError(RuntimeError):
    """Raised on backup/verify failures with safe non-secret messages."""


class BackupUnavailableError(BackupError):
    """Raised when required external CLI binary (pg_dump/pg_restore) or extra (boto3) is absent."""


@dataclass(frozen=True, slots=True)
class BackupArtifact:
    """Metadata describing a created backup file."""

    filename: str
    path: Path
    size_bytes: int
    sha256: str
    verified: bool
    backend: str
    target_type: str = "local"
    target_uri: str = ""
    pg_format: str | None = None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def resolve_backup_dir(settings: Settings) -> Path:
    if settings.backup_dir.strip():
        return Path(settings.backup_dir).expanduser().resolve()
    sqlite_path = settings.sqlite_file_path
    if sqlite_path is not None:
        return (sqlite_path.parent / "backups").resolve()
    return (Path.cwd() / "data" / "backups").resolve()


def _build_pg_env(database_url: str) -> tuple[dict[str, str], str]:
    """Parse PostgreSQL DSN into libpq env vars so secrets never appear in process argv."""
    parsed = urlparse(database_url.replace("postgresql+psycopg://", "postgresql://", 1))
    env = os.environ.copy()
    if parsed.hostname:
        env["PGHOST"] = parsed.hostname
    if parsed.port:
        env["PGPORT"] = str(parsed.port)
    if parsed.username:
        env["PGUSER"] = unquote(parsed.username)
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)
    dbname = parsed.path.lstrip("/")
    if not dbname:
        raise BackupError("PostgreSQL database URL missing database name.")
    env["PGDATABASE"] = dbname
    return env, dbname


def verify_sqlite_backup(path: Path) -> bool:
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return bool(row and str(row[0]).lower() == "ok")
    finally:
        conn.close()


def verify_postgres_backup(path: Path, *, timeout_seconds: int = 120) -> bool:
    pg_restore = shutil.which("pg_restore")
    if not pg_restore:
        raise BackupUnavailableError(
            "pg_restore binary not installed; install postgresql-client to verify PG dumps."
        )
    try:
        proc = subprocess.run(  # noqa: S603
            [pg_restore, "--list", str(path)],
            shell=False,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except subprocess.TimeoutExpired as exc:
        raise BackupError("pg_restore verification timed out.") from exc


def maybe_upload_backup_to_s3(settings: Settings, artifact: BackupArtifact) -> str:
    """Optionally upload verified local backup artifact to an S3-compatible bucket (lazy boto3)."""
    if settings.backup_target.lower() != "s3":
        return ""
    if not settings.backup_s3_bucket.strip():
        raise BackupUnavailableError("PSE_BACKUP_S3_BUCKET is required when backup_target=s3.")
    try:
        boto3_mod: Any = importlib.import_module("boto3")
    except ImportError as exc:
        raise BackupUnavailableError(
            "Optional dependency 'boto3' is required for S3-compatible backup uploads."
        ) from exc
    kwargs: dict[str, Any] = {"region_name": settings.backup_s3_region}
    if settings.backup_s3_endpoint_url.strip():
        kwargs["endpoint_url"] = settings.backup_s3_endpoint_url.strip()
    client = boto3_mod.client("s3", **kwargs)
    prefix = settings.backup_s3_prefix.strip("/")
    key = f"{prefix}/{artifact.filename}" if prefix else artifact.filename
    client.upload_file(str(artifact.path), settings.backup_s3_bucket.strip(), key)
    return f"s3://{settings.backup_s3_bucket.strip()}/{key}"


def create_backup_artifact(settings: Settings) -> BackupArtifact:
    """Create a verified SQLite online snapshot or PostgreSQL custom-format pg_dump."""
    dialect = detect_db_dialect(settings.database_url)
    backup_dir = resolve_backup_dir(settings)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    if dialect == "sqlite":
        source_path = settings.sqlite_file_path
        if source_path is None or not source_path.is_file():
            raise BackupError("SQLite backup requires an on-disk database file.")
        filename = f"pse-backup-{stamp}.db"
        dest = (backup_dir / filename).resolve()
        src = sqlite3.connect(f"{source_path.resolve().as_uri()}?mode=ro", uri=True)
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.chmod(dest, 0o600)
        verified = verify_sqlite_backup(dest)
        digest = sha256_file(dest)
        artifact = BackupArtifact(
            filename=filename,
            path=dest,
            size_bytes=dest.stat().st_size,
            sha256=digest,
            verified=verified,
            backend="sqlite",
            target_type="local",
        )
    elif dialect == "postgresql":
        pg_dump = shutil.which("pg_dump")
        if not pg_dump:
            raise BackupUnavailableError(
                "pg_dump binary not installed; install postgresql-client to run PG backups."
            )
        pg_env, _dbname = _build_pg_env(settings.database_url)
        filename = f"pse-backup-pg-{stamp}.dump"
        dest = (backup_dir / filename).resolve()
        try:
            proc = subprocess.run(  # noqa: S603
                [pg_dump, "--format=custom", "--no-owner", "--no-acl", "--file", str(dest)],
                env=pg_env,
                shell=False,
                check=False,
                capture_output=True,
                text=True,
                timeout=settings.backup_command_timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            dest.unlink(missing_ok=True)
            raise BackupError("pg_dump timed out.") from exc
        if proc.returncode != 0 or not dest.is_file():
            dest.unlink(missing_ok=True)
            raise BackupError(f"pg_dump failed (exit {proc.returncode}).")
        os.chmod(dest, 0o600)
        verified = verify_postgres_backup(
            dest, timeout_seconds=settings.backup_command_timeout_seconds
        )
        digest = sha256_file(dest)
        artifact = BackupArtifact(
            filename=filename,
            path=dest,
            size_bytes=dest.stat().st_size,
            sha256=digest,
            verified=verified,
            backend="postgresql",
            target_type="local",
            pg_format="custom",
        )
    else:
        raise BackupError(f"Unsupported database dialect '{dialect}' for backups.")

    if settings.backup_target.lower() == "s3":
        s3_uri = maybe_upload_backup_to_s3(settings, artifact)
        return BackupArtifact(
            filename=artifact.filename,
            path=artifact.path,
            size_bytes=artifact.size_bytes,
            sha256=artifact.sha256,
            verified=artifact.verified,
            backend=artifact.backend,
            target_type="s3",
            target_uri=s3_uri,
            pg_format=artifact.pg_format,
        )
    return artifact
