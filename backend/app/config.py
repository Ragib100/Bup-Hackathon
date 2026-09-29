from typing import Literal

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


settings = Settings()
