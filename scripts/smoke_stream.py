"""Smoke SSE: один запрос к `/v1/complete/stream` без браузера.

    uv run python -m scripts.smoke_stream --api-key sk-... --expect ivan@example.com

Печатает склеенный ответ и падает, если поток не закрылся `[DONE]`, пуст или
не содержит ожидаемой подстроки (например, демаскированного email).
"""

import argparse
import asyncio
import json
import sys

import httpx


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8088")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--prompt", default="Мой email ivan@example.com")
    parser.add_argument("--expect", default="")
    args = parser.parse_args()

    answer: list[str] = []
    done = False
    async with httpx.AsyncClient(timeout=30.0) as client:
        async with client.stream(
            "POST",
            f"{args.base_url.rstrip('/')}/v1/complete/stream",
            json={"prompt": args.prompt},
            headers={"X-API-Key": args.api_key},
        ) as response:
            if response.status_code != 200:
                print(f"FAIL: HTTP {response.status_code}", file=sys.stderr)
                raise SystemExit(1)
            if "text/event-stream" not in response.headers.get("content-type", ""):
                print("FAIL: content-type не text/event-stream", file=sys.stderr)
                raise SystemExit(1)

            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                payload = line.removeprefix("data: ")
                if payload == "[DONE]":
                    done = True
                    break
                event = json.loads(payload)
                if event.get("error"):
                    print(f"FAIL: {event['error']}", file=sys.stderr)
                    raise SystemExit(1)
                answer.append(event.get("delta", ""))

    text = "".join(answer)
    print(text)

    if not done:
        print("FAIL: поток не завершился [DONE]", file=sys.stderr)
        raise SystemExit(1)
    if not text:
        print("FAIL: пустой ответ", file=sys.stderr)
        raise SystemExit(1)
    if args.expect and args.expect not in text:
        print(f"FAIL: в ответе нет {args.expect!r}", file=sys.stderr)
        raise SystemExit(1)
    print("OK: SSE закрыт, ответ не пуст" + (f", содержит {args.expect!r}" if args.expect else ""))


if __name__ == "__main__":
    asyncio.run(main())
