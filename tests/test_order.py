"""Unit tests for Fisher's exact test and the order verdict."""

from __future__ import annotations

from collections import Counter

import pytest

from flakelab.engine.baseline import BaselineSummary
from flakelab.engine.order import OrderSummary
from flakelab.engine.stats import failure_rate, fisher_exact


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        # Every run failing in one group and passing in the other: 2 / C(20, 10).
        ((10, 10, 0, 10), 2 / 184756),
        ((5, 5, 0, 5), 2 / 252),
        ((3, 3, 0, 3), 0.1),
        # The textbook example, 1 of 10 against 11 of 14 in total.
        ((1, 10, 11, 14), 0.0027594561852200836),
        ((7, 30, 7, 30), 1.0),
        ((0, 10, 0, 10), 1.0),
    ],
)
def test_fisher_exact(table: tuple[int, int, int, int], expected: float) -> None:
    assert fisher_exact(*table) == pytest.approx(expected, rel=1e-9)


def test_fisher_exact_is_symmetric() -> None:
    assert fisher_exact(2, 12, 9, 15) == pytest.approx(fisher_exact(9, 15, 2, 12))


def test_fisher_exact_rejects_impossible_counts() -> None:
    with pytest.raises(ValueError):
        fisher_exact(5, 4, 0, 4)


def arm(failures: int, passes: int) -> BaselineSummary:
    total = failures + passes
    return BaselineSummary(
        session_id=1,
        experiment_id=1,
        counts=Counter({"failed": failures, "passed": passes}),
        rate=failure_rate(failures, total) if total else None,
        top_failure_message=None,
        problem=None,
    )


def summary(suite: tuple[int, int], alone: tuple[int, int]) -> OrderSummary:
    return OrderSummary(
        session_id=1,
        experiment_id=1,
        suite=arm(*suite),
        alone=arm(*alone),
        p_value=fisher_exact(suite[0], sum(suite), alone[0], sum(alone)),
        earlier_tests=(),
    )


@pytest.mark.parametrize(
    ("suite", "alone", "expected"),
    [
        ((10, 0), (0, 10), "order-victim"),
        ((0, 10), (10, 0), "order-brittle"),
        # Flaky alone, but much worse in the suite: still a victim.
        ((30, 0), (8, 22), "order-victim"),
        ((7, 23), (9, 21), "no-order-effect"),
        ((0, 10), (0, 10), "no-order-effect"),
        # A complete split, but too few runs to tell it from luck.
        ((3, 0), (0, 3), "too-few-runs"),
        ((0, 0), (0, 10), "no-result"),
    ],
)
def test_verdict(suite: tuple[int, int], alone: tuple[int, int], expected: str) -> None:
    assert summary(suite, alone).verdict == expected
