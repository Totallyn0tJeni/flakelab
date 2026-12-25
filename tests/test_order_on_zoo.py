"""Check the order experiment against the flaky zoo.

For every case with an "order" entry in `zoo/manifest.json`, the order
experiment must reach the verdict recorded there. The two order-dependent
cases must be caught, and the controls (a stable test and two tests that are
flaky for other reasons) must not be blamed on order.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, get_args

import pytest

from flakelab.engine.baseline import BaselineConfig
from flakelab.engine.order import OrderVerdict, run_order_experiment
from flakelab.store.db import Store

ROOT = Path(__file__).resolve().parent.parent
CASES: list[dict[str, Any]] = json.loads((ROOT / "zoo" / "manifest.json").read_text("utf-8"))[
    "cases"
]

# Runs in each arm. Ten is enough when the test always fails in one arm and
# always passes in the other. A flaky control needs more, so that it lands on
# "no order effect" rather than "too few runs".
CONSISTENT_RUNS = 10
FLAKY_RUNS = 30

EXPECTATIONS = [
    pytest.param(case, expectation, id=f"{case['id']} in {' '.join(expectation['suite'])}")
    for case in CASES
    for expectation in case.get("order", [])
]


def test_every_order_dependent_case_has_an_order_expectation() -> None:
    missing = [
        case["id"]
        for case in CASES
        if case["category"].startswith("order-dependent") and not case.get("order")
    ]
    assert not missing, f"add an 'order' entry to zoo/manifest.json for: {missing}"


def test_order_expectations_use_known_verdicts() -> None:
    known = set(get_args(OrderVerdict))
    used = {e["verdict"] for case in CASES for e in case.get("order", [])}
    assert used <= known, f"unknown verdicts: {used - known}"


@pytest.mark.parametrize(("case", "expectation"), EXPECTATIONS)
def test_order_experiment_reaches_the_expected_verdict(
    tmp_path: Path, case: dict[str, Any], expectation: dict[str, Any]
) -> None:
    flaky = any(e["behaviour"] == "flaky" for e in case.get("baseline", []))
    runs = FLAKY_RUNS if flaky else CONSISTENT_RUNS
    store = Store(tmp_path / "data")
    try:
        summary = run_order_experiment(
            BaselineConfig(
                repo=ROOT,
                target=case["test"],
                suite=tuple(expectation["suite"]),
                runs=runs,
                jobs=4,
                timeout_s=120,
                seed=1,
            ),
            store,
        )
    finally:
        store.close()

    assert summary.verdict == expectation["verdict"], (
        f"in the suite {summary.suite.failures}/{runs} failed, "
        f"alone {summary.alone.failures}/{runs} failed, p = {summary.p_value:.2g}"
    )
    # For the order-dependent cases, the test blamed in the manifest must be
    # among the tests that ran first.
    for culprit in case.get("polluters", []) + case.get("state_setters", []):
        assert culprit in summary.earlier_tests
