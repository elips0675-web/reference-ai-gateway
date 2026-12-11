from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    env: str = "dev"

    database_url: str = (
        "postgresql+asyncpg://app_user:app_password@127.0.0.1:5433/ai_gateway"
    )
    database_admin_url: str = (
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/ai_gateway"
    )
    redis_url: str = "redis://127.0.0.1:6380/0"
    clickhouse_url: str = ""
    clickhouse_database: str = "default"

    provider: str = "mock"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    api_key_pepper: str = "change-me-in-env"
    admin_token: str = "dev-admin-token"

    default_monthly_budget_microusd: int = 10_000_000
    price_in_microusd_per_mtok: int = 3_000_000
    price_out_microusd_per_mtok: int = 15_000_000
    max_output_tokens: int = 512
    quota_ttl_seconds: int = 60 * 60 * 24 * 40


@lru_cache
def get_settings() -> Settings:
    return Settings()
