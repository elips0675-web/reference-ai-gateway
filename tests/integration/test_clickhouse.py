"""Живой ClickHouse: таблица, запись и чтение обратно.

Тест пропускается, если `CLICKHOUSE_URL` пуст или сервис не поднят.
"""

import uuid

import httpx
import pytest

from app.analytics import ClickHouseSink
from app.config import get_settings


@pytest.mark.integration
async def test_usage_event_roundtrip_in_clickhouse() -> None:
    settings = get_settings()
    if not settings.clickhouse_url:
        pytest.skip("CLICKHOUSE_URL не задан")

    sink = ClickHouseSink(settings.clickhouse_url, settings.clickhouse_database)
    url = settings.clickhouse_url.rstrip("/") + "/"
    tenant_id = uuid.uuid4()
    event_id = uuid.uuid4().int >> 64

    try:
        try:
            await sink.ensure_table()
        except httpx.HTTPError as exc:
            pytest.skip(f"ClickHouse недоступен: {type(exc).__name__}")

        await sink.record(event_id, tenant_id, 11, 22, 33)

        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                url,
                params={
                    "database": settings.clickhouse_database,
                    "query": (
                        "SELECT tenant_id, tokens_in, tokens_out, cost_microusd "
                        f"FROM usage_events WHERE event_id = {event_id} FORMAT JSON"
                    ),
                },
            )
            response.raise_for_status()
            rows = response.json()["data"]

            assert len(rows) == 1
            assert rows[0]["tenant_id"] == str(tenant_id)
            assert (int(rows[0]["tokens_in"]), int(rows[0]["tokens_out"])) == (11, 22)
            assert int(rows[0]["cost_microusd"]) == 33

            # Убираем синтетическую строку: id вне диапазона bigserial не должен
            # оставаться в общей таблице (иначе он ломает смысл «event_id из PG»).
            cleanup = await client.post(
                url,
                params={
                    "database": settings.clickhouse_database,
                    "mutations_sync": "2",
                    "query": f"ALTER TABLE usage_events DELETE WHERE event_id = {event_id}",
                },
            )
            cleanup.raise_for_status()
    finally:
        await sink.aclose()
