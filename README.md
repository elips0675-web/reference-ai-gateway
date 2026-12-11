# Reference-AI-Gateway

Мультитенантный AI-шлюз: изоляция данных в PostgreSQL, квоты по стоимости
(а не по числу запросов), маскирование ПДн до внешней модели, SSE-стриминг и
копия расходов в ClickHouse.

Это **учебный reference-проект**, а не продукт: цель — показать изоляцию
арендаторов, учёт денег и работу с ПДн на уровне, который проверяется тестами,
а не описывается словами. Границы проверенного перечислены ниже.

## Что проверено, а что нет

| Утверждение | Статус |
|---|---|
| RLS: без `app.tenant_id` — 0 строк, чужой арендатор не видит данные | проверено `tests/integration/test_rls.py` на PostgreSQL 17 + pgvector |
| Запись в чужого арендатора отклоняется политикой `WITH CHECK` | проверено тем же тестом |
| Ключи читаются только через `SECURITY DEFINER`, прямого SELECT нет | проверено тестом авторизации (401/200) и грантами в миграции |
| `tenant_id` из тела запроса отклоняется (422), арендатор — только из ключа | проверено `tests/integration/test_api.py` |
| `/v1/usage` не показывает расход чужого арендатора | проверено тем же тестом (IDOR на уровне API) |
| Исходные ПДн не попадают в логи | проверено `caplog`-тестом; в логе uvicorn за живой прогон email не найден |
| Token Bucket по микродолларам атомарен, резерв возвращается | проверено `tests/integration/test_limiter_redis.py` на Redis 7 |
| ПДн маскируются до провайдера, демаскирование восстанавливает текст | проверено юнит-тестами, включая разрыв плейсхолдера на чанках |
| Деньги только целые, без `float` | юнит-тесты + гейт semgrep (0 находок) |
| Идемпотентность `Idempotency-Key` | проверено интеграционным тестом |
| SSE `/v1/complete/stream` | проверено интеграционным тестом и `scripts/smoke_stream.py` на живом uvicorn: ответ демаскирован, поток закрыт `[DONE]` |
| OpenAI-совместимый адаптер (`PROVIDER=openai`) | проверен по настоящему HTTP против локального фейка `scripts/fake_openai.py`: провайдер получил только `[EMAIL_1]`/`[PHONE_1]`, ответ демаскирован, в логе фейка сырых ПДн нет; **живой внешний провайдер не проверялся** — нужен ключ и оплата |
| `usage_events` → ClickHouse: dual-write после commit | проверено на живом ClickHouse 24.8: 182 события и 27 846 микро совпали с PostgreSQL до микро |
| Экспорт истории PostgreSQL → ClickHouse идемпотентен | проверено: после удаления строки из ClickHouse догружена одна, повторный запуск — 0 |
| Нагрузочный тест: параллельное списание и 429 | проверено `scripts/loadtest_concurrent.py`: 200 запросов, 50 параллельно → 182×`200`, 18×`429`, у всех `Retry-After`, расход 27 846 ≤ бюджета 50 000, p95 0,77 с |
| k6-сценарий `loadtest/complete.js` | проверено k6 v2.4.0: 501 запрос за 10 с при 50 rps → 252×`200`, 249×`429`, checks 100%, p95 78,43 мс; `/v1/usage` 42 336 ≤ бюджета 50 000, копия в ClickHouse 252 события / 42 336 микро совпала |
| Прогон 01.12.2026 | `42 passed`, `ruff` чисто, `lint-imports` 1/1, semgrep 0 находок, RLS-гейт PASS; плюс SSE и адаптер через локальный фейк по HTTP, k6-нагрузка |
| p95 и COGS на проде | **не измерялись** — локальный стенд, не продакшн-нагрузка |
| Маршрутизация `confidential` только в локальный контур | **не сделана**: адаптер есть, политики по уровню данных нет |

Все утверждения строкой «проверено» подтверждены интеграционными тестами или
живым прогоном на локальном стеке; чего ещё нет — перечислено выше и не
выдаётся за сделанное.

## Быстрый старт

```powershell
# 1. Сервисы: PostgreSQL 17 + pgvector, Redis 7, ClickHouse 24.8
docker compose up -d postgres redis clickhouse

# 2. Зависимости (Python 3.12; uv поставит сам)
uv sync
Copy-Item .env.example .env

# 3. Схема и проверка RLS
uv run alembic upgrade head
uv run python scripts/check_rls_gate.py

# 4. Ключ и ручной запрос
uv run python -m scripts.seed_dev --name demo --budget 10000000
uv run uvicorn app.main:app --port 8088
```

```powershell
curl -X POST http://127.0.0.1:8088/v1/complete `
  -H "X-API-Key: <ключ из seed_dev>" `
  -H "Content-Type: application/json" `
  -d '{"prompt":"Мой email ivan@example.com"}'
```

Ответ содержит `masked_prompt` (что ушло провайдеру) и `answer` (что вернулось
после демаскирования): персональные данные не покидают контур. Провайдер по
умолчанию — `mock`; `PROVIDER=openai` + `OPENAI_BASE_URL`/`OPENAI_API_KEY`
переключают на любой OpenAI-совместимый `/chat/completions`.

## Стриминг, расходы и нагрузка

```powershell
# SSE: печатает склеенный ответ и проверяет [DONE]
uv run python -m scripts.smoke_stream --api-key <ключ> --expect ivan@example.com

# Догрузить историю расходов в ClickHouse (идемпотентно)
uv run python -m scripts.export_usage

# Конкурентная квота: 200 запросов, 50 параллельно, бюджет 50 000 микро
uv run python -m scripts.loadtest_concurrent `
  --api-key <ключ> --requests 200 --concurrency 50 --budget 50000

# k6, если он установлен: 50 запросов в секунду, 10 секунд
k6 run -e BASE_URL=http://127.0.0.1:8088 -e API_KEY=<ключ> `
  -e RATE=50 -e DURATION=10s loadtest/complete.js
```

Проверить адаптер без ключа внешнего провайдера можно на локальном фейке:
он отвечает эхом уже маскированного промта и пишет полученное в лог.

```powershell
uv run python -m scripts.fake_openai --port 8099 --log fake-openai.log
# шлюз в другом окне:
$env:PROVIDER="openai"; $env:OPENAI_BASE_URL="http://127.0.0.1:8099/v1"
$env:OPENAI_API_KEY="sk-fake"; uv run uvicorn app.main:app --port 8088
```

`GET /v1/usage` отдаёт расход текущего арендатора из PostgreSQL. ClickHouse —
аналитическая копия: запись best-effort после commit, потеря лечится экспортом.

## Тесты и гейты

```powershell
uv run pytest -q                 # unit всегда, integration — при живых сервисах
uv run ruff check .
uv run lint-imports              # app.api не имеет права импортировать app.db/sqlalchemy
uvx semgrep --config .semgrep/no-float-money.yml --error app/
uv run python scripts/check_rls_gate.py
```

Без запущенных PostgreSQL/Redis/ClickHouse интеграционные тесты **пропускаются**
с причиной, а не падают: `pytest -q` покажет `skipped`. Это видно в отчёте, и
именно поэтому статус «проверено» нельзя ставить по одному зелёному unit-прогону.

## Структура

```
app/
  config.py        настройки (pydantic-settings)
  db.py            пул, system_session и tenant_session с SET LOCAL
  models.py        tenants, api_keys (ORM)
  auth.py          API-ключ -> tenant_id, только хэш ключа
  cost.py          целочисленная стоимость, пополнение ведра
  limiter.py       Lua Token Bucket в Redis, TIME из Redis
  security/        маскирование ПДн и демаскирование SSE
  providers/       mock и OpenAI-совместимый адаптер, выбор по настройке
  analytics.py     best-effort копия расхода в ClickHouse
  service.py       резерв -> вызов -> корректировка -> расход
  api/             HTTP-слой (без импорта БД — контракт import-linter)
migrations/        alembic: схема, RLS, политики, гранты
scripts/           RLS-гейт, сид, экспорт, SSE-smoke, нагрузка, фейк провайдера
loadtest/          k6-сценарий конкурентного списания
tests/             unit и integration (пропуск без сервисов)
```

## Инварианты

1. `tenant_id` — только из проверенного ключа; тело запроса его не задаёт.
2. Любая таблица с `tenant_id` — `ENABLE` + `FORCE ROW LEVEL SECURITY`.
3. `SET LOCAL` живёт в транзакции; пул не переносит контекст между запросами.
4. Деньги — `BIGINT` микродоллары; `float` в финансовых полях запрещён гейтом.
5. Бюджет резервируется до вызова и корректируется после факта; ошибка
   провайдера возвращает резерв.
6. ПДн маскируются до внешнего вызова; расход пишется в PostgreSQL, копия —
   в ClickHouse. Квота не зависит от доступности аналитики.

## Что осталось

1. Живой внешний провайдер: нужен ключ и оплата, поэтому проверены
   подставной транспорт и локальный фейк по HTTP, но не реальный вендор.
2. Маршрутизация `confidential` в локальный контур: адаптер есть, политики
   по уровню данных нет.
3. p95 и COGS на продакшн-нагрузке: локальные цифры есть, прод — нет.

## Лицензия

MIT — см. `LICENSE`. Код и документы в репозитории — собственные.
