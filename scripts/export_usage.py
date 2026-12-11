"""Догрузить историю расходов из PostgreSQL в ClickHouse.

    uv run python -m scripts.export_usage

Идемпотентно по `event_id` и без курсора-максимума: история PostgreSQL
перебирается батчами, у ClickHouse спрашивается, каких id там нет, и
вставляются только отсутствующие. Поэтому «дырка» в середине (ClickHouse был
недоступен) тоже закрывается, а повторный запуск ничего не дублирует.
"""

import asyncio
import json
import sys
from datetime import UTC

import asyncpg
import httpx

from app.analytics import ClickHouseSink
from app.config import get_settings

BATCH = 500


async def _existing_ids(
    client: httpx.AsyncClient, url: str, database: str, ids: list[int]
) -> set[int]:
    if not ids:
        return set()
    id_list = ",".join(str(value) for value in ids)
    response = await client.post(
        url,
        params={
            "database": database,
            "query": f"SELECT event_id FROM usage_events WHERE event_id IN ({id_list}) FORMAT JSON",
        },
    )
    response.raise_for_status()
    return {int(row["event_id"]) for row in response.json().get("data") or []}


async def main() -> None:
    settings = get_settings()
    if not settings.clickhouse_url:
        print("CLICKHOUSE_URL не задан", file=sys.stderr)
        raise SystemExit(2)

    sink = ClickHouseSink(settings.clickhouse_url, settings.clickhouse_database)
    await sink.ensure_table()

    ch_url = settings.clickhouse_url.rstrip("/") + "/"
    dsn = settings.database_admin_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)

    exported = 0
    scanned = 0
    cursor = 0
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            while True:
                rows = await conn.fetch(
                    """
                    SELECT id, tenant_id, tokens_in, tokens_out, cost_microusd, created_at
                    FROM usage_events
                    WHERE id > $1
                    ORDER BY id
                    LIMIT $2
                    """,
                    cursor,
                    BATCH,
                )
                if not rows:
                    break

                cursor = int(rows[-1]["id"])
                scanned += len(rows)
                ids = [int(row["id"]) for row in rows]
                existing = await _existing_ids(client, ch_url, settings.clickhouse_database, ids)
                missing = [row for row in rows if int(row["id"]) not in existing]
                if not missing:
                    continue

                lines = []
                for row in missing:
                    created = row["created_at"].astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
                    lines.append(
                        json.dumps(
                            {
                                "event_id": row["id"],
                                "tenant_id": str(row["tenant_id"]),
                                "tokens_in": row["tokens_in"],
                                "tokens_out": row["tokens_out"],
                                "cost_microusd": row["cost_microusd"],
                                "created_at": created,
                            }
                        )
                    )
                response = await client.post(
                    ch_url,
                    params={
                        "database": settings.clickhouse_database,
                        "query": "INSERT INTO usage_events FORMAT JSONEachRow",
                    },
                    content="\n".join(lines) + "\n",
                )
                response.raise_for_status()
                exported += len(missing)
                print(f"догружено: {exported}, просканировано: {scanned}, cursor: {cursor}")
    finally:
        await conn.close()
        await sink.aclose()

    print(f"OK: просканировано {scanned}, догружено {exported} событий")


if __name__ == "__main__":
    asyncio.run(main())
