"""
app/core/config.py
------------------
Centralised application configuration loaded from environment variables
and the .env file.  All other modules should import `settings` from here —
never read os.environ directly.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, List

from pydantic import AnyHttpUrl, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# ---------------------------------------------------------------------------
# Resolve the project root once so we can build reliable absolute paths.
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve()          # app/core/config.py
PROJECT_ROOT = _HERE.parent.parent.parent  # tri9t-ai-assignment/


class Settings(BaseSettings):
    """
    Application settings.

    All fields can be overridden via environment variables or the .env file.
    Pydantic-settings performs automatic type coercion, so e.g. setting
    ALLOWED_ORIGINS='["http://localhost:3000"]' in .env works correctly.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        # Extra fields in .env are silently ignored — keeps things flexible
        # without crashing when the file has comments or future additions.
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Application metadata
    # ------------------------------------------------------------------
    PROJECT_NAME: str = "Medical Device Document Backend"
    VERSION: str = "0.1.0"
    DESCRIPTION: str = (
        "Hierarchical PDF parsing, versioning, diffing, "
        "and AI-powered QA generation for medical device documents."
    )
    API_V1_STR: str = "/api/v1"
    DEBUG: bool = False

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------
    # Default to a file-based SQLite database at the project root.
    # Override with a full SQLAlchemy URL for production (e.g. PostgreSQL).
    DATABASE_URL: str = f"sqlite:///{PROJECT_ROOT / 'app.db'}"

    # SQLite-specific: enable WAL journal mode for better concurrent reads.
    # Ignored for non-SQLite databases.
    SQLITE_WAL_MODE: bool = True

    # ------------------------------------------------------------------
    # File storage
    # ------------------------------------------------------------------
    # Directory where uploaded PDFs are persisted on disk.
    UPLOAD_DIR: Path = PROJECT_ROOT / "data" / "uploads"
    # Directory where generated QA outputs are exported as JSON.
    OUTPUT_DIR: Path = PROJECT_ROOT / "data" / "outputs"
    # Maximum upload size in bytes (default: 50 MB).
    MAX_UPLOAD_SIZE_BYTES: int = 50 * 1024 * 1024

    # ------------------------------------------------------------------
    # AI / Gemini
    # ------------------------------------------------------------------
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"
    # Maximum tokens to send in a single Gemini request.
    GEMINI_MAX_INPUT_TOKENS: int = 30_000

    # ── MongoDB ──────────────────────────────────────────────────────
    MONGO_URI: str = "mongodb://localhost:27017"
    MONGO_DB_NAME: str = "medical_device_qa"

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    ALLOWED_ORIGINS: List[str] = ["http://localhost:3000", "http://localhost:8000"]

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def _parse_origins(cls, v: object) -> object:
        """
        Accept either a JSON-encoded list string (from .env) or an actual
        Python list.  This makes the env-var syntax forgiving.
        """
        if isinstance(v, str):
            import json
            return json.loads(v)
        return v

    # ------------------------------------------------------------------
    # Security (reserved for future JWT / API-key auth)
    # ------------------------------------------------------------------
    SECRET_KEY: str = "CHANGE-ME-IN-PRODUCTION"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # ------------------------------------------------------------------
    # Derived helpers (not env vars — computed from other settings)
    # ------------------------------------------------------------------
    @property
    def is_sqlite(self) -> bool:
        """True when the configured database is SQLite."""
        return self.DATABASE_URL.startswith("sqlite")

    def ensure_directories(self) -> None:
        """Create UPLOAD_DIR and OUTPUT_DIR if they do not already exist."""
        self.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        self.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Return the singleton Settings instance.

    Using lru_cache means the .env file is read exactly once per process
    lifetime, regardless of how many times get_settings() is called.
    This is the correct FastAPI pattern for dependency-injected settings.
    """
    return Settings()


# Module-level singleton for direct imports elsewhere in the codebase.
# Prefer `get_settings()` in FastAPI dependencies to allow test overrides.
settings: Settings = get_settings()
