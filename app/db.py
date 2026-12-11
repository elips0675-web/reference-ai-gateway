from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

_settings = get_settings()

engine = create_async_engine(
    _settings.database_url,
    pool_size=10,
    max_overflow=5,
    pool_timeout=2.0,
    pool_pre_ping=True,
)

SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """Сессия без арендатора: только tenants/api_keys, не документы.

    Таблицы с tenant_id защищены RLS, поэтому без `app.tenant_id` они
    недоступны — это fail-closed, а не «забыли условие».
    """
    async with SessionFactory() as session:
        async with session.begin():
            yield session


@asynccontextmanager
async def tenant_session(tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    """Сессия с арендатором на время транзакции.

    `set_config(..., is_local=true)` живёт до COMMIT и сбрасывается до
    возврата соединения в пул: с PgBouncer в transaction pooling чужой
    контекст не утечёт.
    """
    async with SessionFactory() as session:
        async with session.begin():
            await session.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            yield session
