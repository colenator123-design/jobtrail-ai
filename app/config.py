"""Runtime settings read from environment variables.

Settings are read on every call (cheap) so tests and the MCP server can change
environment variables without import-order tricks.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql+psycopg://jobtrail:jobtrail@localhost:5432/jobtrail"


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_key: str | None
    timezone: str
    llm_provider: str
    ollama_url: str
    ollama_model: str
    llm_timeout_seconds: float
    jd_token_budget: int
    followup_days_saved: int
    followup_days_applied: int
    followup_days_interviewing: int


def get_settings() -> Settings:
    env = os.environ.get
    provider = env("JOBTRAIL_LLM_PROVIDER", "ollama").strip().lower()
    if provider not in {"ollama", "rules"}:
        raise ValueError("JOBTRAIL_LLM_PROVIDER must be 'ollama' or 'rules'")
    return Settings(
        database_url=env("JOBTRAIL_DATABASE_URL", DEFAULT_DATABASE_URL),
        api_key=env("JOBTRAIL_API_KEY") or None,
        timezone=env("JOBTRAIL_TIMEZONE", "Asia/Taipei"),
        llm_provider=provider,
        ollama_url=env("OLLAMA_URL", "http://localhost:11434").rstrip("/"),
        ollama_model=env("OLLAMA_MODEL", "qwen3:1.7b"),
        llm_timeout_seconds=float(env("JOBTRAIL_LLM_TIMEOUT_SECONDS", "90")),
        jd_token_budget=_int_env("JOBTRAIL_JD_TOKEN_BUDGET", 1500, minimum=200),
        followup_days_saved=_int_env("JOBTRAIL_FOLLOWUP_DAYS_SAVED", 3, minimum=1),
        followup_days_applied=_int_env("JOBTRAIL_FOLLOWUP_DAYS_APPLIED", 7, minimum=1),
        followup_days_interviewing=_int_env("JOBTRAIL_FOLLOWUP_DAYS_INTERVIEWING", 5, minimum=1),
    )
