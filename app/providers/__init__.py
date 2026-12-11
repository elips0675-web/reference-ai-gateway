"""Выбор провайдера по настройкам, а не по коду запроса."""

from functools import lru_cache

from app.config import get_settings
from app.providers.base import (
    Completion,
    Provider,
    ProviderError,
    StreamChunk,
    Usage,
)
from app.providers.mock import MockProvider
from app.providers.openai_compatible import OpenAICompatibleProvider

__all__ = [
    "Completion",
    "MockProvider",
    "OpenAICompatibleProvider",
    "Provider",
    "ProviderError",
    "StreamChunk",
    "Usage",
    "get_provider",
]


@lru_cache
def get_provider() -> Provider:
    settings = get_settings()
    if settings.provider == "mock":
        return MockProvider()
    if settings.provider == "openai":
        if not settings.openai_api_key:
            raise ProviderError("OPENAI_API_KEY is required for PROVIDER=openai")
        return OpenAICompatibleProvider(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.openai_model,
        )
    raise ProviderError(f"unknown provider: {settings.provider}")
