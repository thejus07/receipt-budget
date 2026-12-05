"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]

# Load .env from project root if it exists (never overrides real env vars)
_ROOT_DIR = Path(__file__).resolve().parents[2]
if load_dotenv is not None:
    load_dotenv(_ROOT_DIR / ".env", override=False)


class Settings(BaseModel):
    """Runtime settings for Receipt Budget."""

    app_env: str = Field(default_factory=lambda: os.getenv("APP_ENV", "development"))
    app_secret_key: str = Field(
        default_factory=lambda: os.getenv("APP_SECRET_KEY", "dev-only-secret-change-in-production")
    )
    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            o.strip()
            for o in os.getenv(
                "ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
            ).split(",")
            if o.strip()
        ]
    )
    log_level: str = Field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))

    # Supabase
    supabase_url: str = Field(default_factory=lambda: os.getenv("SUPABASE_URL", ""))
    supabase_anon_key: str = Field(default_factory=lambda: os.getenv("SUPABASE_ANON_KEY", ""))
    supabase_service_role_key: str = Field(
        default_factory=lambda: os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    )
    supabase_jwt_secret: str = Field(default_factory=lambda: os.getenv("SUPABASE_JWT_SECRET", ""))
    supabase_storage_bucket: str = Field(
        default_factory=lambda: os.getenv("SUPABASE_STORAGE_BUCKET", "receipts")
    )

    # PostgreSQL
    database_url: str = Field(default_factory=lambda: os.getenv("DATABASE_URL", ""))

    # AI
    gemini_api_key: str = Field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_vision_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_VISION_MODEL", "gemini-2.5-flash")
    )
    gemini_embedding_model: str = Field(
        default_factory=lambda: os.getenv("GEMINI_EMBEDDING_MODEL", "text-embedding-004")
    )
    anthropic_api_key: str = Field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    claude_model: str = Field(
        default_factory=lambda: os.getenv("CLAUDE_MODEL", "claude-3-5-sonnet-latest")
    )

    # Rate limits
    rate_limit_uploads_per_hour: int = Field(
        default_factory=lambda: int(os.getenv("RATE_LIMIT_UPLOADS_PER_HOUR", "20"))
    )
    rate_limit_ai_per_hour: int = Field(
        default_factory=lambda: int(os.getenv("RATE_LIMIT_AI_PER_HOUR", "40"))
    )

    @property
    def is_supabase_configured(self) -> bool:
        return bool(
            self.supabase_url
            and not self.supabase_url.startswith("https://your-project")
            and self.supabase_anon_key
            and not self.supabase_anon_key.startswith("your-")
        )

    @property
    def jwt_secret(self) -> str:
        if self.supabase_jwt_secret and not self.supabase_jwt_secret.startswith("your-"):
            return self.supabase_jwt_secret
        return self.app_secret_key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
