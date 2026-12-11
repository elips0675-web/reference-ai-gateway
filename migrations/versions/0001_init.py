"""Начальная схема: арендаторы, ключи, документы, идемпотентность, расход.

RLS включён с FORCE на всех таблицах, где есть tenant_id: владелец таблицы
(и приложение, если оно владелец) не обходит политику. Суперпользователь
обходит всегда, поэтому приложение ходит отдельной ролью app_user.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_init"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute(
        """
        CREATE TABLE tenants (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL,
            tier text NOT NULL DEFAULT 'free'
                CHECK (tier IN ('free', 'pro', 'enterprise')),
            monthly_budget_microusd bigint NOT NULL
                CHECK (monthly_budget_microusd >= 0),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE api_keys (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            key_hash text NOT NULL UNIQUE,
            label text NOT NULL DEFAULT 'default',
            created_at timestamptz NOT NULL DEFAULT now(),
            revoked_at timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_api_tenant(p_key_hash text)
        RETURNS uuid
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT tenant_id
            FROM api_keys
            WHERE key_hash = p_key_hash AND revoked_at IS NULL
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION resolve_api_tenant(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION resolve_api_tenant(text) TO app_user")

    op.execute(
        """
        CREATE TABLE documents (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            source_id text NOT NULL,
            content text NOT NULL,
            embedding vector(1024) NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, source_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_documents_tenant ON documents (tenant_id)"
    )
    op.execute(
        """
        CREATE INDEX idx_documents_embedding_hnsw ON documents
            USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            key text NOT NULL,
            response_payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (tenant_id, key)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE usage_events (
            id bigserial PRIMARY KEY,
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            tokens_in integer NOT NULL CHECK (tokens_in >= 0),
            tokens_out integer NOT NULL CHECK (tokens_out >= 0),
            cost_microusd bigint NOT NULL CHECK (cost_microusd >= 0),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_usage_events_tenant_time ON usage_events (tenant_id, created_at)"
    )

    for table in ("api_keys", "documents", "idempotency_keys", "usage_events"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        if table == "api_keys":
            # Политики нет: приложение читает ключи только через
            # resolve_api_tenant() с SECURITY DEFINER. Прямой SELECT — 0 строк.
            continue
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table} ON {table}
                USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
                WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)
            """
        )

    # app_user не должен менять ключи и дописывать прошлые расходы.
    op.execute("REVOKE ALL ON api_keys FROM app_user")
    op.execute("REVOKE UPDATE, DELETE ON usage_events FROM app_user")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS usage_events")
    op.execute("DROP TABLE IF EXISTS idempotency_keys")
    op.execute("DROP TABLE IF EXISTS documents")
    op.execute("DROP TABLE IF EXISTS api_keys")
    op.execute("DROP TABLE IF EXISTS tenants")
