"""Token Bucket по стоимости в микродолларах.

Считаем не запросы, а деньги: дешёвый запрос и запрос на 8k токенов — не одно
и то же. Время берём из Redis (`TIME`), а не из часов приложения: у нескольких
инстансов шлюза часы расходятся, и ведро начинает «пополняться» скачками.

Резерв до вызова и корректировка после: без резерва параллельные запросы
одного арендатора проскакивают лимит, потому что проверка и списание не
атомарны.
"""

from dataclasses import dataclass
from uuid import UUID

import redis.asyncio as redis

from app.config import get_settings

_RESERVE_LUA = """
-- KEYS[1] = rl:tenant:<uuid>:budget
-- ARGV[1] = capacity_microusd, ARGV[2] = rate_microusd_per_sec,
-- ARGV[3] = cost_microusd, ARGV[4] = ttl_seconds
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local ttl = tonumber(ARGV[4])

local now_parts = redis.call('TIME')
local now = tonumber(now_parts[1]) * 1000000 + tonumber(now_parts[2])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then tokens = capacity end
if ts == nil then ts = now end

local elapsed = now - ts
if elapsed > 0 then
  tokens = math.min(capacity, tokens + math.floor(elapsed * rate / 1000000))
end

if tokens < cost then
  local need = cost - tokens
  local retry_ms = 0
  if rate > 0 then
    retry_ms = math.ceil(need * 1000000 / rate)
  end
  redis.call('HSET', key, 'tokens', tokens, 'ts', now)
  redis.call('EXPIRE', key, ttl)
  return {0, tokens, retry_ms}
end

tokens = tokens - cost
redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, ttl)
return {1, tokens, 0}
"""

_SETTLE_LUA = """
-- Возврат разницы между резервом и фактом; ARGV[1] может быть 0.
local key = KEYS[1]
local delta = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])

local tokens = tonumber(redis.call('HGET', key, 'tokens'))
if tokens == nil then
  return -1
end
tokens = math.min(capacity, tokens + delta)
redis.call('HSET', key, 'tokens', tokens)
redis.call('EXPIRE', key, ttl)
return tokens
"""


@dataclass(frozen=True)
class Reservation:
    allowed: bool
    remaining_microusd: int
    retry_after_ms: int

    @property
    def retry_after_seconds(self) -> int:
        return max(1, (self.retry_after_ms + 999) // 1000)


class TokenBucket:
    def __init__(self, client: redis.Redis, ttl_seconds: int) -> None:
        self._client = client
        self._ttl = ttl_seconds
        self._reserve = client.register_script(_RESERVE_LUA)
        self._settle = client.register_script(_SETTLE_LUA)

    @classmethod
    def from_settings(cls) -> "TokenBucket":
        settings = get_settings()
        client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        return cls(client, settings.quota_ttl_seconds)

    @staticmethod
    def key(tenant_id: UUID) -> str:
        return f"rl:tenant:{tenant_id}:budget"

    async def reserve(
        self,
        tenant_id: UUID,
        cost_microusd: int,
        capacity_microusd: int,
        rate_microusd_per_sec: int,
    ) -> Reservation:
        result = await self._reserve(
            keys=[self.key(tenant_id)],
            args=[capacity_microusd, rate_microusd_per_sec, cost_microusd, self._ttl],
        )
        allowed, remaining, retry_ms = (int(result[0]), int(result[1]), int(result[2]))
        return Reservation(
            allowed=allowed == 1,
            remaining_microusd=remaining,
            retry_after_ms=retry_ms,
        )

    async def settle(
        self,
        tenant_id: UUID,
        reserved_microusd: int,
        actual_microusd: int,
        capacity_microusd: int,
    ) -> None:
        refund = max(0, reserved_microusd - actual_microusd)
        if refund == 0:
            return
        await self._settle(
            keys=[self.key(tenant_id)],
            args=[refund, capacity_microusd, self._ttl],
        )
