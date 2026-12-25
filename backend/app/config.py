"""Application configuration loaded from environment variables with safe local-first defaults."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed configuration for Private Search Engine."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="PSE_",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Private Search Engine"
    app_version: str = "0.5.0"
    env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"

    # Server
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:5173", "http://localhost:5173"]
    )

    # Security & Admin Auth
    admin_api_key: str = ""
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024, le=50_000_000)
    rate_limit_search_per_minute: int = Field(default=120, ge=1, le=10000)
    rate_limit_admin_per_minute: int = Field(default=30, ge=1, le=10000)

    # Database
    database_url: str = "sqlite:///./data/private_search.db"
    queue_backend: str = "sql"  # sql | redis
    redis_url: str = ""
    js_renderer_url: str = ""

    # Crawler
    crawler_user_agent: str = "PrivateSearchEngineBot/0.1 (+https://localhost/bot-policy)"
    crawler_default_delay_seconds: float = Field(default=1.0, ge=0.0, le=60.0)
    crawler_timeout_seconds: float = Field(default=10.0, ge=0.5, le=120.0)
    crawler_max_concurrency: int = Field(default=4, ge=1, le=32)
    crawler_max_per_domain_concurrency: int = Field(default=1, ge=1, le=8)
    crawler_max_redirects: int = Field(default=5, ge=0, le=20)
    crawler_max_response_bytes: int = Field(default=2_097_152, ge=1024, le=25_000_000)
    crawler_max_retries: int = Field(default=2, ge=0, le=5)
    crawler_respect_robots: bool = True
    crawler_allow_loopback_in_tests: bool = False

    # Indexing & Ranking
    enable_stemming: bool = True
    bm25_k1: float = Field(default=1.2, ge=0.0, le=5.0)
    bm25_b: float = Field(default=0.75, ge=0.0, le=1.0)
    rrf_k: int = Field(default=60, ge=1, le=500)
    keyword_weight: float = Field(default=0.65, ge=0.0, le=1.0)
    semantic_weight: float = Field(default=0.35, ge=0.0, le=1.0)
    freshness_weight: float = Field(default=0.10, ge=0.0, le=1.0)
    pagerank_weight: float = Field(default=0.15, ge=0.0, le=2.0)
    anchor_weight: float = Field(default=0.25, ge=0.0, le=2.0)
    reranker_mode: str = "none"  # none | proximity | onnx_cross_encoder
    reranker_top_k: int = Field(default=20, ge=2, le=100)
    vector_ann_threshold: int = Field(default=512, ge=16, le=1_000_000)

    # Optional Semantic Search
    embeddings_enabled: bool = False
    embedding_provider: str = "none"  # none | fastembed | onnx_local | hash_test
    embedding_model_name: str = "BAAI/bge-small-en-v1.5"
    embedding_model_version: str = "1"
    embedding_cache_dir: Path = Path("./data/models")

    # Privacy & History Retention
    history_retention_days: int = Field(default=30, ge=0, le=3650)
    store_search_history: bool = True

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        normalized = value.upper().strip()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            raise ValueError(f"Invalid log_level '{value}', expected one of {sorted(allowed)}")
        return normalized

    @property
    def sqlite_file_path(self) -> Path | None:
        """Return filesystem path if database_url points to an on-disk SQLite database."""
        prefix = "sqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix) :]
        if raw in ("", ":memory:") or raw.startswith("file::memory:"):
            return None
        return Path(raw)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
