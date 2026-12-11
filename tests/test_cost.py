import pytest

from app.cost import (
    Price,
    estimate_cost_microusd,
    estimate_tokens,
    monthly_rate_microusd_per_sec,
    refill_tokens,
)

PRICE = Price(input_microusd_per_mtok=3_000_000, output_microusd_per_mtok=15_000_000)


def test_cost_is_integer_micros() -> None:
    cost = estimate_cost_microusd(1_000, 500, PRICE)

    assert isinstance(cost, int)
    assert cost == 10_500  # 1000*3e6 + 500*15e6 = 1.05e10 микро / 1e6


def test_cost_never_returns_float_for_odd_numbers() -> None:
    cost = estimate_cost_microusd(1, 1, PRICE)

    assert cost == 18  # (3e6 + 15e6) // 1e6


def test_negative_tokens_rejected() -> None:
    with pytest.raises(ValueError):
        estimate_cost_microusd(-1, 0, PRICE)


def test_refill_is_capped_by_capacity() -> None:
    assert refill_tokens(0, 0, 10_000_000, capacity=500, rate_per_sec_micro=100) == 500


def test_refill_uses_integer_seconds() -> None:
    # 0.5 c при 100 микро/с = 50 микро, без потери на float.
    assert refill_tokens(0, 0, 500_000, capacity=1_000, rate_per_sec_micro=100) == 50


def test_monthly_rate_is_whole_micros() -> None:
    assert monthly_rate_microusd_per_sec(10_000_000) == 3
    assert monthly_rate_microusd_per_sec(2_592_000) == 1


def test_estimate_tokens_minimum_one() -> None:
    assert estimate_tokens("") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
