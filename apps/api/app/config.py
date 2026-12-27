from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = "sqlite+aiosqlite:///./alira_local.db"
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    gemini_api_keys: str = ""
    gemini_primary_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_model: str = "gemini-helium"
    gemini_use_vertexai: bool = False

    groq_api_key: str = ""
    groq_primary_model: str = "qwen/qwen3.8-27b"
    groq_fallback_model: str = "openai/gpt-oss-120b"

    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"

    external_api_timeout_seconds: float = 3.0
    llm_timeout_seconds: float = 15.0
    rate_limit_max_requests: int = 4
    rate_limit_window_seconds: int = 60
    max_concurrent_runs: int = 3
    workspace_idle_ttl_hours: int = 24
    default_workspace_id: str = "public-sandbox"
    trust_proxy_headers: bool = False

    @property
    def allowed_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def gemini_api_keys_list(self) -> list[str]:
        return [key.strip() for key in self.gemini_api_keys.split(",") if key.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
