"""The baseline experiment: how often does the test fail when nothing is changed?

Every later experiment is a comparison against this number, so it is measured
first and stored like any other experiment.
"""

from __future__ import annotations

import random
import subprocess
import time
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from flakelab.engine.stats import FailureRate, failure_rate
from flakelab.runner.process import FAILING, PASSING, RunRequest, RunResult, run_once
from flakelab.store.db import Store, timestamp

MAX_START_DELAY_S = 1.0
"""Longest random wait before a run starts. One second covers every phase of the clock."""

Behaviour = Literal["flaky", "always-fails", "never-failed", "no-result"]
"""What the baseline says about a test, before any cause is looked for.

* ``flaky``: it both passed and failed under the same conditions.
* ``always-fails``: it failed every run. That is a consistent failure (a real
  bug, or a test that depends on something missing), not flakiness.
* ``never-failed``: it passed every run. This is not proof that it is stable;
  the failure rate's upper bound says how flaky it could still be.
* ``no-result``: no run produced a pass or a fail, usually a wrong test id.
"""


@dataclass(frozen=True)
class BaselineConfig:
    repo: Path
    target: str
    suite: tuple[str, ...]
    """Paths handed to pytest. Empty means the target runs on its own."""
    runs: int
    jobs: int
    timeout_s: float
    seed: int
    env: Mapping[str, str] = field(default_factory=dict)
    """Extra environment variables for every run, such as ``TZ``."""


@dataclass(frozen=True)
class BaselineSummary:
    session_id: int
    experiment_id: int
    counts: Counter[str]
    rate: FailureRate | None
    """None when no run produced a pass or a fail."""
    top_failure_message: str | None
    problem: str | None
    """Why the test did not run, when at least one run could not execute it."""

    @property
    def failures(self) -> int:
        return sum(n for outcome, n in self.counts.items() if outcome in FAILING)

    @property
    def passes(self) -> int:
        return sum(n for outcome, n in self.counts.items() if outcome in PASSING)

    @property
    def excluded(self) -> int:
        return sum(self.counts.values()) - self.failures - self.passes

    @property
    def behaviour(self) -> Behaviour:
        if self.rate is None:
            return "no-result"
        if self.rate.failures == 0:
            return "never-failed"
        if self.rate.failures == self.rate.total:
            return "always-fails"
        return "flaky"


def normalize_target(target: str) -> str:
    """Use forward slashes in the file part, as pytest does on every platform."""
    path, separator, rest = target.partition("::")
    return path.replace("\\", "/") + separator + rest


@dataclass(frozen=True)
class PlannedRun:
    arm: str
    """Which side of the experiment the run belongs to, e.g. "baseline" or "alone"."""
    request: RunRequest
    delay_s: float
    """How long to wait before starting. See ``plan_runs``."""


def start_session(config: BaselineConfig, store: Store) -> int:
    return store.create_session(
        repo=config.repo,
        target=config.target,
        seed=config.seed,
        config={
            "runs": config.runs,
            "jobs": config.jobs,
            "timeout_s": config.timeout_s,
            "suite": list(config.suite),
            "env": dict(config.env),
        },
        commit_sha=_commit_sha(config.repo),
    )


def plan_runs(
    config: BaselineConfig, log_dir: Path, arms: Mapping[str, tuple[str, ...]]
) -> list[PlannedRun]:
    """Plan ``config.runs`` runs for each arm. ``arms`` maps a name to pytest's arguments.

    One generator seeded with the session seed produces every hash seed and
    start delay, so a whole session can be replayed from that one number.

    Run number ``i`` of every arm gets the same hash seed and the same start
    delay. Then the arms differ only in what the experiment changes, and a
    difference in failure rate cannot come from luck in those two.

    Each run waits a random fraction of a second before it starts. Runs of one
    test tend to take the same time, so without this they start at the same
    point in each second, and a test that only fails near a second boundary
    can pass every time.

    The runs of different arms alternate, so a machine that slows down part way
    through a session affects every arm alike.
    """
    rng = random.Random(config.seed)
    seeds = [rng.randrange(1, 2**32) for _ in range(config.runs)]
    delays = [rng.random() * MAX_START_DELAY_S for _ in range(config.runs)]
    planned: list[PlannedRun] = []
    for index in range(config.runs):
        for arm, pytest_args in arms.items():
            prefix = "run" if len(arms) == 1 else f"{arm}"
            planned.append(
                PlannedRun(
                    arm=arm,
                    request=RunRequest(
                        repo=config.repo,
                        target=config.target,
                        pytest_args=pytest_args,
                        log_path=log_dir / f"{prefix}-{index + 1:04d}.log",
                        hash_seed=seeds[index],
                        timeout_s=config.timeout_s,
                        extra_env=config.env,
                    ),
                    delay_s=delays[index],
                )
            )
    return planned


def execute(
    store: Store,
    experiment_id: int,
    planned: list[PlannedRun],
    jobs: int,
    on_result: Callable[[RunResult], None] | None = None,
) -> dict[str, list[RunResult]]:
    """Run every planned run, record each one, and return the results by arm."""
    results: dict[str, list[RunResult]] = {run.arm: [] for run in planned}
    status = "aborted"
    try:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(_timed_run, run.request, run.delay_s): run for run in planned}
            try:
                for future in as_completed(futures):
                    arm = futures[future].arm
                    started_at, result = future.result()
                    # Only this thread touches the database.
                    store.record_run(experiment_id, arm, result, started_at)
                    results[arm].append(result)
                    if on_result is not None:
                        on_result(result)
            except BaseException:
                # Ctrl-C or an internal error: do not start the runs still queued.
                pool.shutdown(wait=False, cancel_futures=True)
                raise
        status = "finished"
    finally:
        store.finish_experiment(experiment_id, status)
    return results


def summarise(
    store: Store, session_id: int, experiment_id: int, arm: str, results: list[RunResult]
) -> BaselineSummary:
    counts = store.outcome_counts(experiment_id, arm)
    failures = sum(n for outcome, n in counts.items() if outcome in FAILING)
    passes = sum(n for outcome, n in counts.items() if outcome in PASSING)
    messages = Counter(r.message for r in results if r.outcome in FAILING and r.message)
    problems = [r.message for r in results if r.outcome == "not_run" and r.message]
    return BaselineSummary(
        session_id=session_id,
        experiment_id=experiment_id,
        counts=counts,
        rate=failure_rate(failures, failures + passes) if failures + passes else None,
        top_failure_message=messages.most_common(1)[0][0] if messages else None,
        problem=problems[0] if problems else None,
    )


def run_baseline(
    config: BaselineConfig,
    store: Store,
    on_result: Callable[[RunResult], None] | None = None,
) -> BaselineSummary:
    """Run the test ``config.runs`` times with nothing changed, alone or inside the suite."""
    session_id = start_session(config, store)
    status = "aborted"
    try:
        experiment_id = store.create_experiment(
            session_id, "baseline", {"suite": list(config.suite), "env": dict(config.env)}
        )
        planned = plan_runs(
            config, store.log_dir(session_id), {"baseline": config.suite or (config.target,)}
        )
        results = execute(store, experiment_id, planned, config.jobs, on_result)
        status = "finished"
    finally:
        store.finish_session(session_id, status)
    return summarise(store, session_id, experiment_id, "baseline", results["baseline"])


def _timed_run(request: RunRequest, delay_s: float) -> tuple[str, RunResult]:
    time.sleep(delay_s)
    started_at = timestamp()
    return started_at, run_once(request)


def _commit_sha(repo: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return completed.stdout.strip() or None if completed.returncode == 0 else None
