"""Создать арендатора и API-ключ для ручных прогонов.

    uv run python -m scripts.seed_dev --name demo --budget 10000000

Печатает ключ один раз: в базе лежит только его хэш.
"""

import argparse
import asyncio
import secrets
import sys

import asyncpg

from app.auth import hash_api_key
from app.config import get_settings


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="demo")
    parser.add_argument("--budget", type=int, default=10_000_000)
    parser.add_argument("--tier", default="free", choices=["free", "pro", "enterprise"])
    args = parser.parse_args()

    settings = get_settings()
    dsn = settings.database_admin_url.replace("postgresql+asyncpg://", "postgresql://")
    key = f"sk-{secrets.token_urlsafe(24)}"

    conn = await asyncpg.connect(dsn)
    try:
        tenant_id = await conn.fetchval(
            """
            INSERT INTO tenants (name, tier, monthly_budget_microusd)
            VALUES ($1, $2, $3)
            RETURNING id
            """,
            args.name,
            args.tier,
            args.budget,
        )
        await conn.execute(
            "INSERT INTO api_keys (tenant_id, key_hash, label) VALUES ($1, $2, 'seed')",
            tenant_id,
            hash_api_key(key),
        )
    finally:
        await conn.close()

    print(f"tenant_id: {tenant_id}")
    print(f"api_key:   {key}")
    print("Ключ не сохраняется: запишите его сейчас.", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
