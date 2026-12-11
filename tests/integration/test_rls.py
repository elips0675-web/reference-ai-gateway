"""IDOR-тест: без арендатора RLS не отдаёт ничего, чужой арендатор — тоже."""

import uuid

import asyncpg
import pytest

from tests.helpers import APP_URL, dsn


def vector_literal(dimensions: int = 1024) -> str:
    return "[" + ",".join(["0"] * dimensions) + "]"


async def seed_tenant(admin: asyncpg.Connection, name: str, budget: int = 10_000_000) -> uuid.UUID:
    return await admin.fetchval(
        "INSERT INTO tenants (name, monthly_budget_microusd) VALUES ($1, $2) RETURNING id",
        name,
        budget,
    )


async def seed_document(admin: asyncpg.Connection, tenant_id: uuid.UUID, source_id: str) -> None:
    await admin.execute(
        """
        INSERT INTO documents (tenant_id, source_id, content, embedding)
        VALUES ($1, $2, $3, $4::vector)
        """,
        tenant_id,
        source_id,
        "секрет арендатора",
        vector_literal(),
    )


@pytest.mark.integration
async def test_without_tenant_context_returns_zero_rows(admin_conn) -> None:
    tenant = await seed_tenant(admin_conn, f"rls-{uuid.uuid4()}")
    await seed_document(admin_conn, tenant, "doc-1")

    app = await asyncpg.connect(dsn(APP_URL))
    try:
        count = await app.fetchval("SELECT count(*) FROM documents")
    finally:
        await app.close()

    assert count == 0


@pytest.mark.integration
async def test_tenant_sees_only_own_rows(admin_conn) -> None:
    tenant_a = await seed_tenant(admin_conn, f"rls-a-{uuid.uuid4()}")
    tenant_b = await seed_tenant(admin_conn, f"rls-b-{uuid.uuid4()}")
    await seed_document(admin_conn, tenant_a, "a-doc")
    await seed_document(admin_conn, tenant_b, "b-doc")

    app = await asyncpg.connect(dsn(APP_URL))
    try:
        async with app.transaction():
            await app.execute("SELECT set_config('app.tenant_id', $1, true)", str(tenant_a))
            rows = await app.fetch("SELECT tenant_id, source_id FROM documents")

        assert [row["source_id"] for row in rows] == ["a-doc"]
        assert all(row["tenant_id"] == tenant_a for row in rows)
    finally:
        await app.close()


@pytest.mark.integration
async def test_cannot_insert_into_another_tenant(admin_conn) -> None:
    tenant_a = await seed_tenant(admin_conn, f"rls-c-{uuid.uuid4()}")
    tenant_b = await seed_tenant(admin_conn, f"rls-d-{uuid.uuid4()}")

    app = await asyncpg.connect(dsn(APP_URL))
    try:
        with pytest.raises(asyncpg.exceptions.InsufficientPrivilegeError):
            async with app.transaction():
                await app.execute("SELECT set_config('app.tenant_id', $1, true)", str(tenant_a))
                await app.execute(
                    """
                    INSERT INTO documents (tenant_id, source_id, content, embedding)
                    VALUES ($1, 'evil', 'чужая запись', $2::vector)
                    """,
                    tenant_b,
                    vector_literal(),
                )
    finally:
        await app.close()
