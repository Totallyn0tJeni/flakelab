"""How a baseline's counts turn into a behaviour."""

from __future__ import annotations

from collections import Counter

import pytest

from flakelab.engine.baseline import BaselineSummary
from flakelab.engine.stats import failure_rate


def summary(**counts: int) -> BaselineSummary:
    failures = counts.get("failed", 0) + counts.get("timeout", 0)
    total = failures + counts.get("passed", 0)
    return BaselineSummary(
        session_id=1,
        experiment_id=1,
        counts=Counter(counts),
        rate=failure_rate(failures, total) if total else None,
        top_failure_message=None,
        problem=None,
    )


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ({"passed": 10}, "never-failed"),
        ({"failed": 10}, "always-fails"),
        ({"passed": 7, "failed": 3}, "flaky"),
        ({"passed": 9, "timeout": 1}, "flaky"),
        # Skipped runs say nothing either way, so they do not make a test flaky.
        ({"passed": 8, "skipped": 2}, "never-failed"),
        ({"not_run": 5}, "no-result"),
    ],
)
def test_behaviour(counts: dict[str, int], expected: str) -> None:
    assert summary(**counts).behaviour == expected
