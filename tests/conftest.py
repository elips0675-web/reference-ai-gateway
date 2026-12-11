import asyncpg
import pytest
import redis.asyncio as redis

from tests.helpers import ADMIN_URL, APP_URL, REDIS_URL, dsn, require_db, require_redis


@pytest.fixture(autouse=True)
async def close_engine_after_test():
    """Закрыть пул до закрытия event loop.

    pytest-asyncio даёт новый цикл на тест, а соединения SQLAlchemy привязаны
    к циклу: без dispose следующий тест получает «Event loop is closed» на
    возврате соединения в пул.
    """
    yield
    from app import analytics
    from app.db import engine

    sink = analytics._sink
    analytics._sink = None
    if sink is not None:
        try:
            await sink.aclose()
        except Exception:  # noqa: BLE001 — клиент мог быть создан в прошлом цикле
            pass
    await engine.dispose()


@pytest.fixture
async def admin_conn():
    await require_db()
    conn = await asyncpg.connect(dsn(ADMIN_URL))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def app_conn():
    await require_db()
    conn = await asyncpg.connect(dsn(APP_URL))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def redis_client():
    await require_redis()
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()
