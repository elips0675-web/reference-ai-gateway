"""Mock-провайдер: воспроизводимый ответ без сети и без денег.

Он не изображает «настоящий» LLM: текст — эхо маскированного промта. Нужен,
чтобы проверять инварианты шлюза в тестах и на чистой установке.
"""

from collections.abc import AsyncIterator

from app.cost import estimate_tokens
from app.providers.base import Completion, StreamChunk, Usage

_CHUNK_SIZE = 12


class MockProvider:
    async def complete(self, prompt: str) -> Completion:
        text = f"[mock-llm] {prompt}"
        return Completion(
            text=text,
            usage=Usage(tokens_in=estimate_tokens(prompt), tokens_out=estimate_tokens(text)),
        )

    async def stream(self, prompt: str) -> AsyncIterator[StreamChunk]:
        text = f"[mock-llm] {prompt}"
        for start in range(0, len(text), _CHUNK_SIZE):
            yield StreamChunk(text=text[start : start + _CHUNK_SIZE])
        yield StreamChunk(
            usage=Usage(tokens_in=estimate_tokens(prompt), tokens_out=estimate_tokens(text))
        )
