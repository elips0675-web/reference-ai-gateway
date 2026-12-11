import json
import logging
import uuid

import httpx
import pytest

from app.auth import hash_api_key
from app.limiter import TokenBucket
from app.main import app as fastapi_app


@pytest.fixture
async def api(admin_conn, redis_client):
    created: list[uuid.UUID] = []
    keys: list[str] = []

    async def make(budget: int = 10_000_000) -> tuple[uuid.UUID, str]:
        key = f"sk-test-{uuid.uuid4()}"
        tenant_id = await admin_conn.fetchval(
            "INSERT INTO tenants (name, monthly_budget_microusd) VALUES ($1, $2) RETURNING id",
            f"api-{uuid.uuid4()}",
            budget,
        )
        await admin_conn.execute(
            "INSERT INTO api_keys (tenant_id, key_hash) VALUES ($1, $2)",
            tenant_id,
            hash_api_key(key),
        )
        created.append(tenant_id)
        keys.append(key)
        return tenant_id, key

    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        yield make, client

    for tenant_id in created:
        await redis_client.delete(TokenBucket.key(tenant_id))
        await admin_conn.execute("DELETE FROM tenants WHERE id = $1", tenant_id)


@pytest.mark.integration
async def test_health_has_no_auth() -> None:
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.integration
async def test_missing_key_is_401(api) -> None:
    _, client = api

    response = await client.post("/v1/complete", json={"prompt": "привет"})

    assert response.status_code == 401


@pytest.mark.integration
async def test_pii_is_masked_before_provider_and_restored_after(api) -> None:
    _, client = api
    _, key = await api[0]()

    response = await client.post(
        "/v1/complete",
        json={"prompt": "Мой email ivan@example.com"},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 200
    body = response.json()
    assert "[EMAIL_1]" in body["masked_prompt"]
    assert "ivan@example.com" not in body["masked_prompt"]
    assert "ivan@example.com" in body["answer"]
    assert isinstance(body["cost_microusd"], int)


@pytest.mark.integration
async def test_idempotency_returns_same_payload(api) -> None:
    _, client = api
    _, key = await api[0]()
    headers = {"X-API-Key": key, "Idempotency-Key": "same-request"}

    first = await client.post("/v1/complete", json={"prompt": "один и тот же"}, headers=headers)
    second = await client.post("/v1/complete", json={"prompt": "один и тот же"}, headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()


@pytest.mark.integration
async def test_exhausted_budget_returns_429_with_retry_after(api) -> None:
    _, client = api
    _, key = await api[0](budget=1)

    response = await client.post(
        "/v1/complete",
        json={"prompt": "дорогой запрос"},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1


@pytest.mark.integration
async def test_tenant_id_in_body_is_rejected(api) -> None:
    """Арендатор берётся только из ключа: тело не подменяет его (IDOR)."""
    _, client = api
    _, key = await api[0]()

    response = await client.post(
        "/v1/complete",
        json={"prompt": "привет", "tenant_id": str(uuid.uuid4())},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 422


@pytest.mark.integration
async def test_usage_is_isolated_between_tenants(api) -> None:
    make, client = api
    _, key_a = await make()
    _, key_b = await make()

    completed = await client.post(
        "/v1/complete",
        json={"prompt": "запрос арендатора A"},
        headers={"X-API-Key": key_a},
    )
    assert completed.status_code == 200

    usage_a = (await client.get("/v1/usage", headers={"X-API-Key": key_a})).json()
    usage_b = (await client.get("/v1/usage", headers={"X-API-Key": key_b})).json()

    assert usage_a["events"] == 1
    assert usage_a["cost_microusd"] > 0
    assert usage_b == {"events": 0, "tokens_in": 0, "tokens_out": 0, "cost_microusd": 0}


@pytest.mark.integration
async def test_stream_returns_sse_and_records_usage(api) -> None:
    _, client = api
    _, key = await api[0]()

    response = await client.post(
        "/v1/complete/stream",
        json={"prompt": "Мой email ivan@example.com"},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert body.rstrip().endswith("data: [DONE]")

    deltas = [
        json.loads(line.removeprefix("data: "))
        for line in body.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    answer = "".join(event["delta"] for event in deltas)
    assert answer
    assert "ivan@example.com" in answer

    usage = (await client.get("/v1/usage", headers={"X-API-Key": key})).json()
    assert usage["events"] == 1


@pytest.mark.integration
async def test_stream_quota_returns_429_before_first_byte(api) -> None:
    _, client = api
    _, key = await api[0](budget=1)

    response = await client.post(
        "/v1/complete/stream",
        json={"prompt": "дорогой запрос"},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) >= 1


@pytest.mark.integration
async def test_pii_is_not_logged(api, caplog) -> None:
    _, client = api
    _, key = await api[0]()

    with caplog.at_level(logging.DEBUG, logger="app"):
        response = await client.post(
            "/v1/complete",
            json={"prompt": "телефон +375 29 123 45 67, email ivan@example.com"},
            headers={"X-API-Key": key},
        )

    assert response.status_code == 200
    logged = caplog.text
    assert "ivan@example.com" not in logged
    assert "123 45 67" not in logged
    assert "ivan@example.com" in response.json()["answer"]


@pytest.mark.integration
async def test_provider_failure_is_502_and_refunds_reserve(api, monkeypatch) -> None:
    _, client = api
    _, key = await api[0]()

    class BrokenProvider:
        async def complete(self, prompt: str):
            raise RuntimeError("upstream is down")

        async def stream(self, prompt: str):
            raise RuntimeError("upstream is down")
            yield

    monkeypatch.setattr("app.service.get_provider", lambda: BrokenProvider())

    response = await client.post(
        "/v1/complete",
        json={"prompt": "привет"},
        headers={"X-API-Key": key},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "provider request failed"

    usage = (await client.get("/v1/usage", headers={"X-API-Key": key})).json()
    assert usage["events"] == 0
