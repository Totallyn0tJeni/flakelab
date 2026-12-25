"""Check the baseline against every case in the flaky zoo.

`tests/test_zoo_is_flaky.py` checks that the zoo itself behaves as intended.
This file checks Flakelab: for every case, `run_baseline` must report the
behaviour (and, where one is built in, the failure rate) that
`zoo/manifest.json` records under "baseline".

Adding a zoo case without a "baseline" entry makes
`test_every_zoo_case_has_a_baseline_expectation` fail, so no case can be
left unchecked.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, get_args

import pytest

from flakelab.engine.baseline import BaselineConfig, Behaviour, run_baseline
from flakelab.engine.stats import wilson_interval
from flakelab.store.db import Store

ROOT = Path(__file__).resolve().parent.parent
CASES: list[dict[str, Any]] = json.loads((ROOT / "zoo" / "manifest.json").read_text("utf-8"))[
    "cases"
]

# A flaky case needs enough runs to see both outcomes. The rarest outcome in
# the zoo is a pass of random-hash-order, at about 18%: 60 runs miss it about
# once in 150,000 attempts.
FLAKY_RUNS = 60
# A case that should give the same outcome every time only needs a few runs to
# show that it does.
CONSISTENT_RUNS = 10
# The built-in rate must fall inside this interval around the measured rate.
# It is wide on purpose, so that across every CI job this check fails by
# chance well under once in a thousand pipeline runs.
RATE_CONFIDENCE = 0.9999


def _label(expectation: dict[str, Any]) -> str:
    parts = []
    if "suite" in expectation:
        parts.append("in " + " ".join(expectation["suite"]))
    for name, value in expectation.get("env", {}).items():
        parts.append(f"{name}={value}")
    return ", ".join(parts) or "alone"


EXPECTATIONS = [
    pytest.param(case, expectation, id=f"{case['id']} {_label(expectation)}")
    for case in CASES
    for expectation in case.get("baseline", [])
]


def test_every_zoo_case_has_a_baseline_expectation() -> None:
    missing = [case["id"] for case in CASES if not case.get("baseline")]
    assert not missing, f"add a 'baseline' entry to zoo/manifest.json for: {missing}"


def test_expectations_use_known_behaviours() -> None:
    known = set(get_args(Behaviour))
    used = {e["behaviour"] for case in CASES for e in case.get("baseline", [])}
    assert used <= known, f"unknown behaviours: {used - known}"


@pytest.mark.parametrize(("case", "expectation"), EXPECTATIONS)
def test_baseline_reports_what_the_manifest_expects(
    tmp_path: Path, case: dict[str, Any], expectation: dict[str, Any]
) -> None:
    env: dict[str, str] = expectation.get("env", {})
    if "TZ" in env and sys.platform == "win32":
        pytest.skip("the TZ variable works differently on Windows")

    expected: str = expectation["behaviour"]
    runs = FLAKY_RUNS if expected == "flaky" else CONSISTENT_RUNS
    store = Store(tmp_path / "data")
    try:
        summary = run_baseline(
            BaselineConfig(
                repo=ROOT,
                target=case["test"],
                suite=tuple(expectation.get("suite", ())),
                runs=runs,
                jobs=4,
                timeout_s=120,
                seed=1,
                env=env,
            ),
            store,
        )
    finally:
        store.close()

    # Every run must have actually run the test: none skipped, none lost.
    assert summary.rate is not None
    assert summary.rate.total == runs, f"only {summary.rate.total} of {runs} runs counted"
    assert summary.behaviour == expected, (
        f"expected {expected}, measured {summary.failures} failures in {runs} runs"
    )

    if "rate" in expectation:
        low, high = wilson_interval(summary.failures, runs, confidence=RATE_CONFIDENCE)
        assert low <= expectation["rate"] <= high, (
            f"built-in rate {expectation['rate']:.1%} is outside the measured "
            f"{RATE_CONFIDENCE:.2%} interval {low:.1%} to {high:.1%}"
        )
