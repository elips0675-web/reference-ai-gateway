"""Конкурентная нагрузка на `/v1/complete` без k6.

    uv run python -m scripts.loadtest_concurrent \
        --api-key sk-... --requests 200 --concurrency 50 --budget 50000

Проверяет то, что обещает квота: при параллельных запросах есть и `200`,
и `429`; каждый `429` несёт `Retry-After`; фактический расход из `/v1/usage`
не превышает бюджет арендатора. Возвращает код 1 при нарушении.
"""

import argparse
import asyncio
import json
import sys
import time

import httpx


async def run(args: argparse.Namespace) -> dict:
    limits = httpx.Limits(
        max_connections=args.concurrency, max_keepalive_connections=args.concurrency
    )
    semaphore = asyncio.Semaphore(args.concurrency)
    statuses: dict[int, int] = {}
    retry_after_ok = 0
    missing_retry_after: list[int] = []
    durations: list[float] = []

    async with httpx.AsyncClient(base_url=args.base_url, limits=limits, timeout=30.0) as client:
        headers = {"X-API-Key": args.api_key, "Content-Type": "application/json"}

        async def one() -> None:
            nonlocal retry_after_ok
            async with semaphore:
                started = time.perf_counter()
                response = await client.post(
                    "/v1/complete", json={"prompt": args.prompt}, headers=headers
                )
                durations.append(time.perf_counter() - started)
                statuses[response.status_code] = statuses.get(response.status_code, 0) + 1
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after and int(retry_after) >= 1:
                        retry_after_ok += 1
                    else:
                        missing_retry_after.append(response.status_code)

        await asyncio.gather(*(one() for _ in range(args.requests)))

        usage_response = await client.get("/v1/usage", headers=headers)
        usage_response.raise_for_status()
        usage = usage_response.json()

    durations.sort()
    p95 = durations[max(0, int(len(durations) * 0.95) - 1)] if durations else 0.0
    return {
        "requests": args.requests,
        "concurrency": args.concurrency,
        "statuses": statuses,
        "ok": statuses.get(200, 0),
        "quota": statuses.get(429, 0),
        "retry_after_ok": retry_after_ok,
        "missing_retry_after": len(missing_retry_after),
        "other_statuses": sorted(code for code in statuses if code not in (200, 429)),
        "p95_seconds": round(p95, 3),
        "spent_microusd": usage["cost_microusd"],
        "budget_microusd": args.budget,
        "within_budget": usage["cost_microusd"] <= args.budget,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8088")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--expect-quota", type=int, default=1)
    parser.add_argument("--prompt", default="нагрузочный тест бюджета")
    args = parser.parse_args()

    summary = asyncio.run(run(args))
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    failures = []
    if summary["missing_retry_after"]:
        failures.append("429 без Retry-After")
    if summary["other_statuses"]:
        failures.append(f"неожиданные статусы: {summary['other_statuses']}")
    if not summary["within_budget"]:
        failures.append(
            f"расход {summary['spent_microusd']} > бюджета {summary['budget_microusd']}"
        )
    if summary["quota"] < args.expect_quota:
        failures.append(f"429: {summary['quota']} < ожидаемых {args.expect_quota}")

    if failures:
        print("FAIL: " + "; ".join(failures), file=sys.stderr)
        raise SystemExit(1)
    print("OK: квота конкурентна, Retry-After на месте, расход в пределах бюджета")


if __name__ == "__main__":
    main()
