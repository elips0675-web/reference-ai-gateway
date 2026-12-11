import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.analytics import close_sink, get_sink
from app.api.routes import router
from app.config import get_settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    sink = get_sink()
    if sink is not None:
        try:
            await sink.ensure_table()
        except Exception as exc:  # noqa: BLE001 — аналитика не блокирует API
            logger.warning("clickhouse init failed (%s)", type(exc).__name__)
    yield
    await close_sink()


app = FastAPI(
    title="AI Gateway (reference)",
    version="0.2.0",
    description=(
        "Мультитенантный шлюз: RLS, квоты по стоимости, маскирование ПДн, "
        "SSE и копия расходов в ClickHouse."
    ),
    lifespan=lifespan,
)
app.include_router(router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "env": get_settings().env}
