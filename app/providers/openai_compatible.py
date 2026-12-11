"""Адаптер OpenAI-совместимого API (`/chat/completions`).

Подходит для OpenAI, локального vLLM/Ollama-совместимого шлюза и корпоративных
прокси: меняется `OPENAI_BASE_URL` и модель, код шлюза — нет.

Живой внешний провайдер в базе не проверялся: для этого нужен ключ и оплата.
Протокол проверен юнит-тестом на подставном HTTP-транспорте.
"""

import json
from collections.abc import AsyncIterator

import httpx

from app.cost import estimate_tokens
from app.providers.base import Completion, StreamChunk, Usage


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._api_key = api_key
        self._model = model
        self._client = client or httpx.AsyncClient(timeout=60.0)
        self._owns_client = client is None

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _payload(self, prompt: str, *, stream: bool) -> dict:
        payload: dict = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return payload

    async def complete(self, prompt: str) -> Completion:
        response = await self._client.post(
            self._endpoint,
            headers=self._headers(),
            json=self._payload(prompt, stream=False),
        )
        response.raise_for_status()
        data = response.json()
        text = data["choices"][0]["message"]["content"] or ""
        usage = data.get("usage") or {}
        return Completion(
            text=text,
            usage=Usage(
                tokens_in=int(usage.get("prompt_tokens") or estimate_tokens(prompt)),
                tokens_out=int(usage.get("completion_tokens") or estimate_tokens(text)),
            ),
        )

    async def stream(self, prompt: str) -> AsyncIterator[StreamChunk]:
        async with self._client.stream(
            "POST",
            self._endpoint,
            headers=self._headers(),
            json=self._payload(prompt, stream=True),
        ) as response:
            response.raise_for_status()
            usage: Usage | None = None
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line.removeprefix("data:").strip()
                if not payload or payload == "[DONE]":
                    break
                event = json.loads(payload)

                raw_usage = event.get("usage")
                if raw_usage:
                    usage = Usage(
                        tokens_in=int(raw_usage.get("prompt_tokens") or 0),
                        tokens_out=int(raw_usage.get("completion_tokens") or 0),
                    )

                for choice in event.get("choices") or []:
                    delta = (choice.get("delta") or {}).get("content")
                    if delta:
                        yield StreamChunk(text=delta)

        if usage is not None and usage.tokens_out > 0:
            yield StreamChunk(usage=usage)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
