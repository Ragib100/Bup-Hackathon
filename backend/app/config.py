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
    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-4-5"
    llm_timeout_s: float = 5.0
    llm_max_per_minute: int = 20  # true → every GET needs a login (turn on once the login page ships, AR-07)

    @property
    def database_url(self) -> str:
        return (f"postgresql+asyncpg://{quote_plus(self.postgres_user)}:{quote_plus(self.postgres_password)}"
                f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}")

    @property
    def db_enabled(self) -> bool:
        return bool(self.postgres_password)


settings = Settings()
