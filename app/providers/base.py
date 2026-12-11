"""Провайдеры модели: общий контракт, mock и OpenAI-совместимый адаптер.

Провайдер получает **уже маскированный** промт. Возвращать исходные ПДн он не
должен: демаскирование делает шлюз, а не внешний сервис.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Usage:
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage


@dataclass(frozen=True)
class StreamChunk:
    """Кусок ответа; usage приходит последним чанком, если провайдер его отдал."""

    text: str = ""
    usage: Usage | None = None


class Provider(Protocol):
    async def complete(self, prompt: str) -> Completion: ...

    def stream(self, prompt: str) -> AsyncIterator[StreamChunk]: ...


class ProviderError(RuntimeError):
    """Провайдер недоступен или вернул ошибку; наружу — 502, без деталей промта."""
