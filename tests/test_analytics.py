"""ClickHouse-копия расходов: best-effort, без падения запроса пользователя."""

import json
from uuid import UUID, uuid4

import httpx

from app import analytics


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_sink_writes_json_each_row() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["query"] = request.url.params["query"]
        seen["database"] = request.url.params["database"]
        seen["body"] = request.content.decode()
        return httpx.Response(200, text="")

    client = _client(handler)
    sink = analytics.ClickHouseSink("http://clickhouse.local:8123", "default", client=client)
    tenant_id = uuid4()
    try:
        await sink.record(42, tenant_id, 10, 20, 300)
    finally:
        await client.aclose()

    assert seen["query"] == "INSERT INTO usage_events FORMAT JSONEachRow"
    assert seen["database"] == "default"
    row = json.loads(seen["body"])
    assert row["event_id"] == 42
    assert row["tenant_id"] == str(tenant_id)
    assert (row["tokens_in"], row["tokens_out"], row["cost_microusd"]) == (10, 20, 300)
    assert row["created_at"]


async def test_sink_ensure_table_sends_ddl() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["query"] = request.url.params["query"]
        return httpx.Response(200, text="")

    client = _client(handler)
    sink = analytics.ClickHouseSink("http://clickhouse.local:8123", "default", client=client)
    try:
        await sink.ensure_table()
    finally:
        await client.aclose()

    assert "CREATE TABLE IF NOT EXISTS usage_events" in seen["query"]
    assert "MergeTree" in seen["query"]


async def test_record_usage_swallows_sink_failure(monkeypatch) -> None:
    class BrokenSink:
        async def record(self, *args, **kwargs) -> None:
            raise httpx.ConnectError("clickhouse is down")

    monkeypatch.setattr(analytics, "get_sink", lambda: BrokenSink())

    event_id = 7
    # Не должно бросить: расход уже зафиксирован в PostgreSQL.
    await analytics.record_usage(event_id, UUID(int=1), 1, 2, 3)


async def test_get_sink_returns_none_without_url(monkeypatch) -> None:
    class NoClickHouse:
        clickhouse_url = ""
        clickhouse_database = "default"

    monkeypatch.setattr(analytics, "_sink", None)
    monkeypatch.setattr(analytics, "get_settings", lambda: NoClickHouse())

    assert analytics.get_sink() is None
