"""Копия расходов в ClickHouse: PostgreSQL остаётся OLTP, аналитика — отдельно.

Запись best-effort: если ClickHouse недоступен, запрос пользователя не падает —
расход уже зафиксирован в PostgreSQL, а потерю видно в логе и лечится
экспортом `scripts/export_usage.py`.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS usage_events
(
    event_id UInt64,
    tenant_id UUID,
    tokens_in UInt32,
    tokens_out UInt32,
    cost_microusd UInt64,
    created_at DateTime64(6, 'UTC')
)
ENGINE = MergeTree
ORDER BY (tenant_id, created_at, event_id)
"""


class UsageSink(Protocol):
    async def ensure_table(self) -> None: ...

    async def record(
        self,
        event_id: int,
        tenant_id: UUID,
        tokens_in: int,
        tokens_out: int,
        cost_microusd: int,
    ) -> None: ...


class ClickHouseSink:
    def __init__(self, url: str, database: str, client: httpx.AsyncClient | None = None) -> None:
        self._url = url.rstrip("/") + "/"
        self._database = database
        self._client = client or httpx.AsyncClient(timeout=3.0)
        self._owns_client = client is None

    async def _post(self, query: str, body: str | None = None) -> None:
        response = await self._client.post(
            self._url,
            params={"database": self._database, "query": query},
            content=body,
        )
        response.raise_for_status()

    async def ensure_table(self) -> None:
        await self._post(_TABLE_DDL)

    async def record(
        self,
        event_id: int,
        tenant_id: UUID,
        tokens_in: int,
        tokens_out: int,
        cost_microusd: int,
    ) -> None:
        row = {
            "event_id": event_id,
            "tenant_id": str(tenant_id),
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_microusd": cost_microusd,
            "created_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
        }
        await self._post(
            "INSERT INTO usage_events FORMAT JSONEachRow",
            json.dumps(row, ensure_ascii=False) + "\n",
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


_sink: ClickHouseSink | None = None


def get_sink() -> ClickHouseSink | None:
    global _sink
    if _sink is not None:
        return _sink
    settings = get_settings()
    if not settings.clickhouse_url:
        return None
    _sink = ClickHouseSink(settings.clickhouse_url, settings.clickhouse_database)
    return _sink


async def record_usage(
    event_id: int,
    tenant_id: UUID,
    tokens_in: int,
    tokens_out: int,
    cost_microusd: int,
) -> None:
    sink = get_sink()
    if sink is None:
        return
    try:
        await sink.record(event_id, tenant_id, tokens_in, tokens_out, cost_microusd)
    except Exception as exc:  # noqa: BLE001 — аналитика не должна ломать запрос
        logger.warning("clickhouse write failed (%s), event_id=%s", type(exc).__name__, event_id)


async def close_sink() -> None:
    global _sink
    if _sink is not None:
        await _sink.aclose()
        _sink = None
