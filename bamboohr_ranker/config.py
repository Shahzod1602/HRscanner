"""Configuration loaded from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Config:
    # BambooHR
    bamboohr_subdomain: str = field(default_factory=lambda: _require("BAMBOOHR_SUBDOMAIN"))
    bamboohr_api_key: str = field(default_factory=lambda: _require("BAMBOOHR_API_KEY"))

    # OpenAI
    openai_api_key: str = field(default_factory=lambda: _require("OPENAI_API_KEY"))
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o"))

    # Concurrency & retries
    max_concurrent_downloads: int = field(
        default_factory=lambda: int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "5"))
    )
    max_concurrent_scoring: int = field(
        default_factory=lambda: int(os.getenv("MAX_CONCURRENT_SCORING", "3"))
    )
    http_timeout: float = field(default_factory=lambda: float(os.getenv("HTTP_TIMEOUT", "60")))
    max_retries: int = field(default_factory=lambda: int(os.getenv("MAX_RETRIES", "4")))
    retry_base_delay: float = field(
        default_factory=lambda: float(os.getenv("RETRY_BASE_DELAY", "1.0"))
    )

    # Resume parsing
    max_resume_chars: int = field(
        default_factory=lambda: int(os.getenv("MAX_RESUME_CHARS", "16000"))
    )

    # Storage
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "bamboohr_ranker.db"))
    checkpoint_path: str = field(
        default_factory=lambda: os.getenv("CHECKPOINT_PATH", "run_checkpoint.json")
    )
    output_dir: str = field(default_factory=lambda: os.getenv("OUTPUT_DIR", "reports"))

    # BambooHR base URL (override for testing)
    bamboohr_base_url: str = field(
        default_factory=lambda: os.getenv("BAMBOOHR_BASE_URL", "")
    )

    def ats_base_url(self) -> str:
        if self.bamboohr_base_url:
            return self.bamboohr_base_url.rstrip("/")
        return f"https://api.bamboohr.com/api/gateway.php/{self.bamboohr_subdomain}/v1"


def _require(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. "
            "See .env.example for all required variables."
        )
    return val


# Singleton loaded once at import time (lazy – only instantiated when accessed)
_config: Config | None = None


def get_config() -> Config:
    global _config
    if _config is None:
        _config = Config()
    return _config
