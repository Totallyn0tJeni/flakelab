"""The order experiment: does running other tests first change the outcome?

The test runs the same number of times in two arms:

* ``suite``: inside the suite, after the tests that normally run before it.
* ``alone``: on its own.

Run ``i`` of both arms shares its hash seed and start delay (see
``plan_runs``), so the arms differ only in which tests ran first. Fisher's
exact test then says whether the difference in failure rate is more than luck.

Two kinds of order dependence come out of this:

* a **victim** passes alone and fails in the suite, because an earlier test
  leaves state behind that breaks it;
* a **brittle** test fails alone and passes in the suite, because it relies on
  an earlier test to set something up.

Finding *which* earlier test is responsible is a later step.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from flakelab.engine.baseline import (
    BaselineConfig,
    BaselineSummary,
    execute,
    plan_runs,
    start_session,
    summarise,
)
from flakelab.engine.stats import fisher_exact
from flakelab.runner.process import FAILING, RunResult
from flakelab.store.db import Store

OrderVerdict = Literal[
    "order-victim", "order-brittle", "no-order-effect", "too-few-runs", "no-result"
]
"""What the order experiment concluded.

* ``order-victim``: fails more often in the suite than alone.
* ``order-brittle``: fails more often alone than in the suite.
* ``no-order-effect``: any difference is small enough to be luck.
* ``too-few-runs``: even a complete split (every run failing in one arm and
  passing in the other) would not be convincing with this many runs.
* ``no-result``: one of the arms never produced a pass or a fail.
"""

SIGNIFICANCE = 0.001
"""A difference counts as real when luck would produce it less often than this.

One in a thousand rather than the usual one in twenty, because a wrong
"order-dependent" verdict sends someone hunting for a polluter that does not
exist. Ten runs in each arm are enough for a test that always fails in one arm
and always passes in the other.
"""


@dataclass(frozen=True)
class OrderSummary:
    session_id: int
    experiment_id: int
    suite: BaselineSummary
    alone: BaselineSummary
    p_value: float
    """How likely a split at least this uneven is if order made no difference."""
    earlier_tests: tuple[str, ...]
    """Tests that ran before the target inside the suite, in the order they ran."""

    @property
    def verdict(self) -> OrderVerdict:
        in_suite, alone = self.suite.rate, self.alone.rate
        if in_suite is None or alone is None:
            return "no-result"
        if self.p_value < SIGNIFICANCE:
            return "order-victim" if in_suite.rate > alone.rate else "order-brittle"
        if fisher_exact(in_suite.total, in_suite.total, 0, alone.total) >= SIGNIFICANCE:
            return "too-few-runs"
        return "no-order-effect"


def run_order_experiment(
    config: BaselineConfig,
    store: Store,
    on_result: Callable[[RunResult], None] | None = None,
) -> OrderSummary:
    """Run the target ``config.runs`` times inside ``config.suite`` and as many times alone."""
    if not config.suite:
        raise ValueError("the order experiment needs a suite to run the test inside")

    session_id = start_session(config, store)
    status = "aborted"
    try:
        experiment_id = store.create_experiment(
            session_id, "order", {"suite": list(config.suite), "env": dict(config.env)}
        )
        planned = plan_runs(
            config,
            store.log_dir(session_id),
            {"suite": config.suite, "alone": (config.target,)},
        )
        results = execute(store, experiment_id, planned, config.jobs, on_result)
        status = "finished"
    finally:
        store.finish_session(session_id, status)

    suite = summarise(store, session_id, experiment_id, "suite", results["suite"])
    alone = summarise(store, session_id, experiment_id, "alone", results["alone"])
    p_value = fisher_exact(
        suite.failures, suite.failures + suite.passes, alone.failures, alone.failures + alone.passes
    )
    return OrderSummary(
        session_id=session_id,
        experiment_id=experiment_id,
        suite=suite,
        alone=alone,
        p_value=p_value,
        earlier_tests=_earlier_tests(config.target, results["suite"]),
    )


def _earlier_tests(target: str, runs: list[RunResult]) -> tuple[str, ...]:
    """The tests that most often ran before the target, in the order they ran.

    With plain pytest the order is the same every time. If a plugin shuffles
    it, the order seen in failing runs is the one that matters, so those runs
    are preferred.
    """
    failing = [r for r in runs if r.outcome in FAILING and target in r.order]
    candidates = failing or [r for r in runs if target in r.order]
    if not candidates:
        return ()
    orders = Counter(r.order[: r.order.index(target)] for r in candidates)
    return orders.most_common(1)[0][0]
