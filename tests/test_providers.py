"""Провайдеры: mock и OpenAI-совместимый адаптер на подставном транспорте.

Живой внешний провайдер здесь не вызывается: нужен ключ и оплата. Проверяется
протокол (`/chat/completions`, SSE-разбор, usage), а не чужой сервис.
"""

import json

import httpx
import pytest

from app.providers.mock import MockProvider
from app.providers.openai_compatible import OpenAICompatibleProvider


async def test_mock_complete_is_deterministic_and_counts_tokens() -> None:
    provider = MockProvider()

    first = await provider.complete("привет")
    second = await provider.complete("привет")

    assert first == second
    assert first.text == "[mock-llm] привет"
    assert first.usage.tokens_in > 0
    assert first.usage.tokens_out > 0


async def test_mock_stream_equals_complete_and_ends_with_usage() -> None:
    provider = MockProvider()
    prompt = "Мой email ivan@example.com"

    chunks = [chunk async for chunk in provider.stream(prompt)]
    text = "".join(chunk.text for chunk in chunks)

    assert text == (await provider.complete(prompt)).text
    assert chunks[-1].usage is not None
    assert chunks[-1].text == ""


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_openai_adapter_sends_masked_prompt_and_parses_usage() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ответ [EMAIL_1]"}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    client = _client(handler)
    provider = OpenAICompatibleProvider(
        base_url="https://llm.local/v1",
        api_key="sk-fake",
        model="test-model",
        client=client,
    )
    try:
        result = await provider.complete("мой email [EMAIL_1]")
    finally:
        await client.aclose()

    assert result.text == "ответ [EMAIL_1]"
    assert result.usage.tokens_in == 7
    assert result.usage.tokens_out == 3
    assert seen["url"] == "https://llm.local/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-fake"
    assert seen["body"]["model"] == "test-model"
    assert seen["body"]["messages"] == [{"role": "user", "content": "мой email [EMAIL_1]"}]
    assert "stream" not in seen["body"]


async def test_openai_adapter_streams_deltas_and_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        events = [
            {"choices": [{"delta": {"content": "При"}}]},
            {"choices": [{"delta": {"content": "вет"}}]},
            {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
        ]
        payload = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        payload += "data: [DONE]\n\n"
        return httpx.Response(200, content=payload.encode())

    client = _client(handler)
    provider = OpenAICompatibleProvider(
        base_url="https://llm.local/v1/",
        api_key="sk-fake",
        model="test-model",
        client=client,
    )
    try:
        chunks = [chunk async for chunk in provider.stream("привет")]
    finally:
        await client.aclose()

    assert "".join(chunk.text for chunk in chunks) == "Привет"
    assert chunks[-1].usage is not None
    assert (chunks[-1].usage.tokens_in, chunks[-1].usage.tokens_out) == (5, 2)


async def test_openai_adapter_raises_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    client = _client(handler)
    provider = OpenAICompatibleProvider(
        base_url="https://llm.local/v1",
        api_key="sk-fake",
        model="test-model",
        client=client,
    )
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await provider.complete("привет")
    finally:
        await client.aclose()
