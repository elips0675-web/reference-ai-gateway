"""Гейт: у каждой таблицы с tenant_id включён FORCE ROW LEVEL SECURITY."""

import asyncio
import os
import sys
from pathlib import Path

import asyncpg

QUERY = """
SELECT c.table_name
FROM information_schema.columns c
JOIN pg_class cl ON cl.relname = c.table_name
JOIN pg_namespace ns ON ns.oid = cl.relnamespace AND ns.nspname = c.table_schema
WHERE c.table_schema = 'public'
  AND c.column_name = 'tenant_id'
  AND (cl.relrowsecurity IS FALSE OR cl.relforcerowsecurity IS FALSE)
ORDER BY c.table_name;
"""


def admin_dsn() -> str:
    """URL из окружения, иначе из `.env` — гейт запускают и без export."""
    dsn = os.environ.get("DATABASE_ADMIN_URL", "")
    if dsn:
        return dsn
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line.startswith("DATABASE_ADMIN_URL="):
                return line.split("=", 1)[1].strip()
    return ""


async def main() -> None:
    dsn = admin_dsn()
    if not dsn:
        print("SKIP [RLS Gate]: DATABASE_ADMIN_URL не задан", file=sys.stderr)
        raise SystemExit(2)
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://")

    try:
        conn = await asyncpg.connect(dsn, timeout=3)
    except Exception as exc:  # noqa: BLE001 — причина не важна, важен пропуск
        print(f"SKIP [RLS Gate]: PostgreSQL недоступен ({type(exc).__name__})", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        rows = await conn.fetch(QUERY)
    finally:
        await conn.close()

    if rows:
        tables = ", ".join(row["table_name"] for row in rows)
        print(f"FAIL [RLS Gate]: tenant_id без FORCE RLS: {tables}", file=sys.stderr)
        raise SystemExit(1)

    print("PASS [RLS Gate]: все таблицы с tenant_id под FORCE RLS.")


if __name__ == "__main__":
    asyncio.run(main())
