"""Runtime settings, read from environment variables or a local .env file."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/cabana"
    redis_url: str = "redis://localhost:6379/0"

    # Auth: email + password accounts, signed session cookie
    secret_key: str = ""  # signs session cookies; set a long random value (a random one is used per process if empty)
    admin_email: str | None = None  # first admin, created at startup if no user has this email yet
    admin_password: str | None = None
    admin_name: str = "Admin"
    session_max_age_hours: int = 168
    cookie_secure: bool = False  # true behind HTTPS (Render)
    login_max_attempts: int = 5  # failed sign-ins per email+IP before a cool-down
    login_window_seconds: int = 900

    # LLM: auto picks OpenAI if OPENAI_API_KEY is set, else Anthropic, else offline (deterministic rubric)
    llm_provider: str = "auto"  # auto | openai | anthropic | offline
    openai_model: str = "gpt-5.4-mini"
    openai_base_url: str = "https://api.openai.com/v1"  # any OpenAI-compatible endpoint
    openai_cost_in_per_mtok: float = 0.75
    openai_cost_out_per_mtok: float = 4.5
    anthropic_api_key: str | None = None
    llm_model: str = "claude-sonnet-5-5"
    llm_cost_in_per_mtok: float = 3.0
    llm_cost_out_per_mtok: float = 15.0

    # Embeddings: "local" (hashed skills, no key), "sentence-transformers", or "openai"
    embedding_provider: str = "local"
    embedding_dim: int = 384
    openai_api_key: str | None = None

    # GitHub: live API first; falls back to seed/github_fixtures/<user>.json
    github_token: str | None = None
    github_fixtures_dir: str = "seed/github_fixtures"

    # Matching
    match_retrieve_k: int = 20
    match_judge_k: int = 10
    match_keep_k: int = 3

    # Queue: set false in tests to run jobs inline
    queue_async: bool = True

    feedback_path: str = "evals/feedback.jsonl"
    eval_report_path: str = "evals/report.md"

    @field_validator("database_url")
    @classmethod
    def psycopg_driver(cls, v: str) -> str:
        """Accept plain postgres:// URLs (Render, Fly, Heroku) and use the psycopg 3 driver."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @property
    def resolved_llm_provider(self) -> str:
        p = self.llm_provider.lower()
        if p == "openai" and self.openai_api_key:
            return "openai"
        if p == "anthropic" and self.anthropic_api_key:
            return "anthropic"
        if p == "auto":
            if self.openai_api_key:
                return "openai"
            if self.anthropic_api_key:
                return "anthropic"
        return "offline"

    @property
    def llm_label(self) -> str:
        p = self.resolved_llm_provider
        return {"openai": f"openai:{self.openai_model}", "anthropic": f"anthropic:{self.llm_model}"}.get(p, "offline")

    @property
    def offline(self) -> bool:
        return self.resolved_llm_provider == "offline"


@lru_cache
def get_settings() -> Settings:
    return Settings()
