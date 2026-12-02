"""Backoff bounds: 500 ms * 2^n, +-25 % jitter, capped at 30 s (same as web and app)."""

from __future__ import annotations

import pytest

from custom_components.espface.client import backoff_delay


@pytest.mark.parametrize("attempt", range(16))
def test_bounds(attempt: int) -> None:
    base = min(30.0, 0.5 * 2**attempt)
    low, mid, high = (backoff_delay(attempt, lambda r=r: r) for r in (0.0, 0.5, 0.999999))
    assert low == pytest.approx(min(30.0, base * 0.75), abs=0.001)
    assert mid == pytest.approx(min(30.0, base), abs=0.001)
    assert high <= 30.0
    assert high == pytest.approx(min(30.0, base * 1.25), abs=0.001)


def test_first_attempts() -> None:
    assert backoff_delay(0, lambda: 0.5) == 0.5
    assert backoff_delay(1, lambda: 0.5) == 1.0
    assert backoff_delay(5, lambda: 0.5) == 16.0
    assert backoff_delay(6, lambda: 0.5) == 30.0
    assert backoff_delay(1000, lambda: 0.0) == 22.5
    assert backoff_delay(-1, lambda: 0.5) == 0.5


def test_random_jitter_stays_in_range() -> None:
    for attempt in range(12):
        for _ in range(50):
            d = backoff_delay(attempt)
            base = min(30.0, 0.5 * 2**attempt)
            assert min(30.0, base * 0.75) - 0.001 <= d <= min(30.0, base * 1.25) + 0.001
