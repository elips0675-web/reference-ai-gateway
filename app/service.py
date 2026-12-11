"""Прикладной слой: квоты, идемпотентность, провайдер и расходы.

Провайдер выбирается настройкой (`PROVIDER=mock|openai`). Шлюз не знает, кто
ответил: он маскирует ПДн до вызова, резервирует бюджет, пишет расход в
PostgreSQL и копирует его в ClickHouse.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.analytics import record_usage
from app.config import get_settings
from app.cost import (
    Price,
    estimate_cost_microusd,
    estimate_tokens,
    monthly_rate_microusd_per_sec,
)
from app.db import system_session, tenant_session
from app.limiter import TokenBucket
from app.providers import Provider, ProviderError, Usage, get_provider
from app.security.pii_vault import EphemeralPIIVault

logger = logging.getLogger(__name__)


class QuotaExceeded(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("monthly budget exhausted")
        self.retry_after_seconds = retry_after_seconds


_bucket: TokenBucket | None = None
_bucket_loop: asyncio.AbstractEventLoop | None = None


def get_bucket() -> TokenBucket:
    """Один клиент на event loop.

    Redis-клиент привязан к циклу: pytest поднимает новый loop на каждый тест,
    и закэшированный клиент старого цикла падает на «Event loop is closed».
    В проде цикл один, поэтому ветка с пересозданием — только для тестов.
    """
    global _bucket, _bucket_loop
    loop = asyncio.get_running_loop()
    if _bucket is None or _bucket_loop is not loop:
        _bucket = TokenBucket.from_settings()
        _bucket_loop = loop
    return _bucket


def price_from_settings() -> Price:
    settings = get_settings()
    return Price(
        input_microusd_per_mtok=settings.price_in_microusd_per_mtok,
        output_microusd_per_mtok=settings.price_out_microusd_per_mtok,
    )


async def _tenant_budget(tenant_id: UUID) -> int:
    """Бюджет берём из строки арендатора, а не из глобальной настройки.

    Иначе тариф одного клиента ограничивал бы всех: лимит — это свойство
    арендатора, а не конфигурации шлюза.
    """
    async with system_session() as session:
        budget = await session.scalar(
            text("SELECT monthly_budget_microusd FROM tenants WHERE id = :tenant_id"),
            {"tenant_id": str(tenant_id)},
        )
    if budget is None:
        raise QuotaExceeded(retry_after_seconds=60)
    return int(budget)


async def _reserve(tenant_id: UUID, tokens_in: int, price: Price) -> tuple[TokenBucket, int, int]:
    """Резерв до вызова: возвращает ведро, бюджет и зарезервированные микро."""
    settings = get_settings()
    budget = await _tenant_budget(tenant_id)
    reserved = estimate_cost_microusd(tokens_in, settings.max_output_tokens, price)
    bucket = get_bucket()
    reservation = await bucket.reserve(
        tenant_id=tenant_id,
        cost_microusd=reserved,
        capacity_microusd=budget,
        rate_microusd_per_sec=monthly_rate_microusd_per_sec(budget),
    )
    if not reservation.allowed:
        raise QuotaExceeded(reservation.retry_after_seconds)
    return bucket, budget, reserved


async def _record_usage_event(
    tenant_id: UUID,
    tokens_in: int,
    tokens_out: int,
    cost_microusd: int,
) -> int:
    """Пишет расход в PostgreSQL и копирует в ClickHouse после commit."""
    async with tenant_session(tenant_id) as session:
        event_id = await session.scalar(
            text(
                """
                INSERT INTO usage_events (tenant_id, tokens_in, tokens_out, cost_microusd)
                VALUES (:tenant_id, :tokens_in, :tokens_out, :cost)
                RETURNING id
                """
            ),
            {
                "tenant_id": str(tenant_id),
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost": cost_microusd,
            },
        )
    await record_usage(
        event_id=int(event_id),
        tenant_id=tenant_id,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_microusd=cost_microusd,
    )
    return int(event_id)


def _reported_or_estimate(reported: int, text_value: str) -> int:
    return reported if reported > 0 else estimate_tokens(text_value)


async def _read_idempotent(tenant_id: UUID, key: str) -> dict | None:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT response_payload
                    FROM idempotency_keys
                    WHERE tenant_id = :tenant_id
                      AND key = :key
                      AND expires_at > now()
                    """
                ),
                {"tenant_id": str(tenant_id), "key": key},
            )
        ).first()
    return None if row is None else dict(row[0])


async def _store_idempotent(tenant_id: UUID, key: str, payload: dict) -> None:
    async with tenant_session(tenant_id) as session:
        try:
            await session.execute(
                text(
                    """
                    INSERT INTO idempotency_keys (tenant_id, key, response_payload, expires_at)
                    VALUES (:tenant_id, :key, CAST(:payload AS jsonb), now() + interval '24 hours')
                    ON CONFLICT (tenant_id, key) DO NOTHING
                    """
                ),
                {
                    "tenant_id": str(tenant_id),
                    "key": key,
                    "payload": json.dumps(payload, ensure_ascii=False),
                },
            )
        except IntegrityError:
            # Гонка двух одинаковых ключей: побеждает вставка, остальные читают её.
            pass


async def complete(
    tenant_id: UUID,
    prompt: str,
    idempotency_key: str | None,
) -> dict:
    if idempotency_key:
        cached = await _read_idempotent(tenant_id, idempotency_key)
        if cached is not None:
            return cached

    vault = EphemeralPIIVault()
    masked_prompt = vault.mask(prompt)
    tokens_in = estimate_tokens(masked_prompt)
    price = price_from_settings()
    bucket, budget, reserved = await _reserve(tenant_id, tokens_in, price)

    try:
        result = await get_provider().complete(masked_prompt)
    except Exception as exc:  # noqa: BLE001 — наружу уходит 502 без деталей
        logger.warning("provider complete failed (%s)", type(exc).__name__)
        # Резерв возвращается: пользователь не получил ответ и не должен платить.
        await bucket.settle(
            tenant_id=tenant_id,
            reserved_microusd=reserved,
            actual_microusd=0,
            capacity_microusd=budget,
        )
        raise ProviderError("provider request failed") from exc

    tokens_in = _reported_or_estimate(result.usage.tokens_in, masked_prompt)
    tokens_out = _reported_or_estimate(result.usage.tokens_out, result.text)
    actual = estimate_cost_microusd(tokens_in, tokens_out, price)
    await bucket.settle(
        tenant_id=tenant_id,
        reserved_microusd=reserved,
        actual_microusd=actual,
        capacity_microusd=budget,
    )

    await _record_usage_event(tenant_id, tokens_in, tokens_out, actual)

    payload = {
        "answer": vault.unmask_text(result.text),
        "masked_prompt": masked_prompt,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_microusd": actual,
    }
    if idempotency_key:
        await _store_idempotent(tenant_id, idempotency_key, payload)
    return payload


async def _stream_response(
    tenant_id: UUID,
    provider: Provider,
    masked_prompt: str,
    vault: EphemeralPIIVault,
    tokens_in: int,
    bucket: TokenBucket,
    budget: int,
    reserved: int,
    price: Price,
) -> AsyncIterator[str]:
    """Поток без буферизации ответа; расход пишется после закрытия потока."""
    parts: list[str] = []
    usage: Usage | None = None
    failed = False

    async def upstream() -> AsyncIterator[str]:
        nonlocal usage
        async for chunk in provider.stream(masked_prompt):
            if chunk.usage is not None:
                usage = chunk.usage
            if chunk.text:
                parts.append(chunk.text)
                yield chunk.text

    try:
        async for text_part in vault.unmask_stream(upstream()):
            yield text_part
    except ProviderError:
        failed = True
        raise
    finally:
        masked_output = "".join(parts)
        tokens_out = _reported_or_estimate(
            usage.tokens_out if usage is not None else 0, masked_output
        )
        actual = estimate_cost_microusd(tokens_in, tokens_out, price)
        if failed and not parts:
            # Ни одного байта ответа не ушло — резерв возвращается целиком.
            actual = 0
        await bucket.settle(
            tenant_id=tenant_id,
            reserved_microusd=reserved,
            actual_microusd=actual,
            capacity_microusd=budget,
        )
        await _record_usage_event(tenant_id, tokens_in, tokens_out, actual)


async def open_stream(tenant_id: UUID, prompt: str) -> AsyncIterator[str]:
    """Резерв и проверка квоты — до первого байта ответа.

    Поэтому 429 можно вернуть обычным HTTP-ответом, а не внутри SSE.
    """
    vault = EphemeralPIIVault()
    masked_prompt = vault.mask(prompt)
    tokens_in = estimate_tokens(masked_prompt)
    price = price_from_settings()
    bucket, budget, reserved = await _reserve(tenant_id, tokens_in, price)
    return _stream_response(
        tenant_id=tenant_id,
        provider=get_provider(),
        masked_prompt=masked_prompt,
        vault=vault,
        tokens_in=tokens_in,
        bucket=bucket,
        budget=budget,
        reserved=reserved,
        price=price,
    )


async def usage_summary(tenant_id: UUID) -> dict:
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT count(*) AS events,
                           coalesce(sum(tokens_in), 0) AS tokens_in,
                           coalesce(sum(tokens_out), 0) AS tokens_out,
                           coalesce(sum(cost_microusd), 0) AS cost_microusd
                    FROM usage_events
                    """
                )
            )
        ).one()
    return {
        "events": int(row.events),
        "tokens_in": int(row.tokens_in),
        "tokens_out": int(row.tokens_out),
        "cost_microusd": int(row.cost_microusd),
    }
