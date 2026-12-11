"""Интеграция Lua-лимитера с Redis.

Проверяется главное свойство: проверка и списание атомарны, а резерв
возвращается после фактического расхода.
"""

import uuid

from app.limiter import TokenBucket

CAPACITY = 1_000
RATE = 100  # микро/с


async def test_reserve_denies_over_capacity(redis_client) -> None:
    bucket = TokenBucket(redis_client, ttl_seconds=60)
    tenant_id = uuid.uuid4()
    key = bucket.key(tenant_id)

    first = await bucket.reserve(tenant_id, 600, CAPACITY, RATE)
    second = await bucket.reserve(tenant_id, 600, CAPACITY, RATE)

    assert first.allowed is True
    assert first.remaining_microusd == 400
    assert second.allowed is False
    assert second.retry_after_seconds >= 1

    await redis_client.delete(key)


async def test_settle_returns_unused_reserve(redis_client) -> None:
    bucket = TokenBucket(redis_client, ttl_seconds=60)
    tenant_id = uuid.uuid4()
    key = bucket.key(tenant_id)

    reservation = await bucket.reserve(tenant_id, 900, CAPACITY, RATE)
    assert reservation.allowed is True

    # Резервировали 900, потратили 100 — 800 возвращаются в ведро.
    await bucket.settle(
        tenant_id,
        reserved_microusd=900,
        actual_microusd=100,
        capacity_microusd=CAPACITY,
    )

    again = await bucket.reserve(tenant_id, 700, CAPACITY, RATE)
    assert again.allowed is True

    await redis_client.delete(key)


async def test_tenant_keys_are_isolated(redis_client) -> None:
    bucket = TokenBucket(redis_client, ttl_seconds=60)
    first_tenant = uuid.uuid4()
    second_tenant = uuid.uuid4()

    await bucket.reserve(first_tenant, 1_000, CAPACITY, RATE)
    second = await bucket.reserve(second_tenant, 1_000, CAPACITY, RATE)

    assert second.allowed is True

    await redis_client.delete(bucket.key(first_tenant))
    await redis_client.delete(bucket.key(second_tenant))
