import os
from pathlib import Path

import asyncpg
import pytest
import redis.asyncio as redis


def load_env_file() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


load_env_file()

DEFAULTS = {
    "DATABASE_ADMIN_URL": "postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/ai_gateway",
    "DATABASE_URL": "postgresql+asyncpg://app_user:app_password@127.0.0.1:5433/ai_gateway",
    "REDIS_URL": "redis://127.0.0.1:6380/0",
}
for key, value in DEFAULTS.items():
    os.environ.setdefault(key, value)

ADMIN_URL = os.environ["DATABASE_ADMIN_URL"]
APP_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]


def dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


async def require_db() -> None:
    try:
        conn = await asyncpg.connect(dsn(ADMIN_URL), timeout=2)
    except Exception:  # noqa: BLE001 — причина не важна, важен пропуск
        pytest.skip("PostgreSQL недоступен: docker compose up -d postgres")
    else:
        await conn.close()


async def require_redis() -> None:
    client = redis.Redis.from_url(REDIS_URL)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("Redis недоступен: docker compose up -d redis")
    finally:
        await client.aclose()
