"""Стоимость запроса и пополнение ведра — только целочисленная арифметика.

Ни одно денежное значение не должно быть float: округление копеек в
финансовом контуре — это баг, который видно через месяц. Гейт
`.semgrep/no-float-money.yml` ловит возврат float-полей.
"""

from dataclasses import dataclass

MICROUSD_PER_USD = 1_000_000


@dataclass(frozen=True)
class Price:
    input_microusd_per_mtok: int
    output_microusd_per_mtok: int


def estimate_cost_microusd(tokens_in: int, tokens_out: int, price: Price) -> int:
    """Стоимость в микродолларах, округление вниз до целого микро.

    Цена задана за миллион токенов, поэтому делим на 1_000_000 один раз
    в конце, а не на каждом слагаемом.
    """
    if tokens_in < 0 or tokens_out < 0:
        raise ValueError("tokens must be non-negative")
    if price.input_microusd_per_mtok < 0 or price.output_microusd_per_mtok < 0:
        raise ValueError("price must be non-negative")
    numerator = (
        tokens_in * price.input_microusd_per_mtok
        + tokens_out * price.output_microusd_per_mtok
    )
    return numerator // 1_000_000


def refill_tokens(
    tokens: int,
    last_ts_micros: int,
    now_micros: int,
    capacity: int,
    rate_per_sec_micro: int,
) -> int:
    """Пополнение ведра без float: возвращает токены, не больше capacity."""
    if capacity < 0 or rate_per_sec_micro < 0:
        raise ValueError("capacity and rate must be non-negative")
    elapsed = max(0, now_micros - last_ts_micros)
    added = (elapsed * rate_per_sec_micro) // 1_000_000
    return min(capacity, tokens + added)


def monthly_rate_microusd_per_sec(budget_microusd: int, days: int = 30) -> int:
    """Скорость пополнения: бюджет делится на окно, а не на число запросов."""
    if budget_microusd < 0 or days <= 0:
        raise ValueError("budget must be non-negative and days positive")
    return budget_microusd // (days * 24 * 60 * 60)


def estimate_tokens(text: str) -> int:
    """Грубая оценка без токенизатора: 4 символа на токен, минимум 1.

    Для точного счёта адаптер провайдера вернёт usage; это значение нужно
    только для резерва до вызова.
    """
    return max(1, (len(text) + 3) // 4)
