from typing import Literal
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime config. Values come from env / .env (see .env.example)."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    sim_base_url: str = "http://localhost:8000"
    sim_timeout_s: float = 3.0
    refresh_interval_s: float = 3.0
    forecast_horizon_ticks: int = 32
    decision_mode: Literal["manual", "auto"] = "manual"
    auto_confidence_min: float = 0.6
    cors_origin: str = "http://localhost:5173"
    log_level: str = "INFO"

    # Postgres (optional: without a password the backend runs in-memory only)
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "fuelops"
    postgres_password: str = ""
    postgres_db: str = "fuelops"
    db_timeout_s: float = 2.0
    snapshot_keep: int = 5000

    # Auth (SA-03). Empty JWT_SECRET → random per start (sessions end on restart).
    # Empty ADMIN_PASSWORD → no admin is seeded.
    jwt_secret: str = ""
    jwt_ttl_hours: int = 8
    admin_password: str = ""
    cookie_secure: bool = False  # set true when served over HTTPS
    auth_reads: bool = False

    # GenAI explanations (SA-05). Empty key → template texts only (counted as llm fallbacks).
    # LLM_PROVIDER: auto = Claude if ANTHROPIC_API_KEY is set, else Gemini if GEMINI_API_KEY is set, else templates.
    llm_provider: Literal["auto", "anthropic", "gemini"] = "auto"
    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-4-5"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    llm_timeout_s: float = 5.0
    llm_max_per_minute: int = 20
    # Planner (RS-06): greedy won the benchmark (docs/results/optimizer.md); "lp" = OR-Tools with greedy fallback.
    planner: Literal["greedy", "lp", "rl"] = "greedy"
    gemini_max_per_minute: int = 4  # free tier quota is small and shared by everything using the key
    gemini_timeout_s: float = 20.0  # free tier measured 3–9 s; calls run in the background, never on the tick path

    @property
    def llm(self) -> tuple[str, str, str] | None:
        """(provider, api key, model) that will be used, or None → templates only."""
        use_claude = self.llm_provider == "anthropic" or (self.llm_provider == "auto" and self.anthropic_api_key)
        if use_claude and self.anthropic_api_key:
            return "anthropic", self.anthropic_api_key, self.llm_model
        if self.llm_provider in ("gemini", "auto") and self.gemini_api_key:
            return "gemini", self.gemini_api_key, self.gemini_model
        return None

    @property
    def database_url(self) -> str:
        return (f"postgresql+asyncpg://{quote_plus(self.postgres_user)}:{quote_plus(self.postgres_password)}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}")

    @property
    def db_enabled(self) -> bool:
        return bool(self.postgres_password)


settings = Settings()
