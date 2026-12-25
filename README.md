# Flakelab

Flakelab diagnoses **why** a pytest test is flaky. It reruns a suspect test
under controlled conditions (test order, clock, random seeds, CPU load,
network), works out which condition changes the outcome, and prints the
shortest command that reproduces the failure.

> **Status: early development.** Flakelab can measure how often a test fails
> and tell whether test order is the cause. The other causes come next. See the
> roadmap below.

## Usage

```bash
flakelab diagnose zoo/network/test_nw_fetch_status.py::test_status_endpoint_replies_ok --runs 40
```

Real output from this repository's own zoo test, which calls a service that
drops a quarter of its connections:

```text
flakelab baseline: zoo/network/test_nw_fetch_status.py::test_status_endpoint_replies_ok
40 runs, on its own, seed 1528171295
40 runs: 7 failed, 33 passed
Failure rate 17.5% (95% interval: 8.7% to 31.9%)

Flaky: failed 7 of 40 runs.
Most common failure: AssertionError: assert b'' == b'ok'
```

Each run is a fresh Python process, so nothing leaks between runs. Useful
options:

| Option | Meaning |
| --- | --- |
| `--runs N` | How many times to run the test (default 30) |
| `--suite PATH` | Run the test inside a larger set of tests instead of alone; repeatable |
| `--jobs N` | Runs to execute at once (default 1; more is faster but adds load) |
| `--timeout S` | Kill a run after this many seconds (default 300) |
| `--seed N` | Replay the per-run hash seeds of an earlier session |
| `--order` | With `--suite`: also run the test alone and say whether test order changes the outcome |

### Is it test order?

```bash
flakelab diagnose zoo/order_victim/test_ov_b_victim.py::test_registry_starts_empty \
    --suite zoo/order_victim --order --runs 10
```

With `--order`, Flakelab runs the test the same number of times inside the
suite and on its own, and compares the two failure rates with Fisher's exact
test. Run number *i* of both sides gets the same hash seed and start delay, so
the only difference between them is which tests ran first. The verdict is one
of:

| Verdict | Meaning |
| --- | --- |
| Order-dependent (victim) | Fails more often after other tests run. One of them leaves something behind. |
| Order-dependent (brittle) | Fails more often alone. It relies on an earlier test to set something up. |
| No order effect | Any difference is small enough to be luck. |
| Too few runs | Even a complete split could be luck. Use `--runs 10` or more. |

A difference only counts when luck would produce it less than once in 1,000
tries, because a wrong "order-dependent" verdict sends you hunting for a test
that is not to blame. For a victim or brittle test, Flakelab lists the tests
that ran before it. Finding which one is responsible is the next phase.

Results and logs are stored in `.flakelab/` inside your project, which ignores
itself in git.

## Why

Existing tools tell you *that* a test is flaky, usually by spotting a pass
after a retry. Working out the cause is still done by hand. Flakelab automates
that step with controlled experiments and statistics.

## The flaky zoo

`zoo/` holds small, deliberately flaky tests, one per root cause, each with a
known answer recorded in `zoo/manifest.json`. They are how we know whether
Flakelab's verdicts are right. See [zoo/README.md](zoo/README.md).

## Development

Requires Python 3.10 or newer.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Run the checks:

```bash
python -m pytest        # tests, including verification of the zoo
ruff check .            # lint
ruff format --check .   # formatting
mypy                    # type checking
```

A plain `pytest` never collects `zoo/` directly, because those tests fail on
purpose. `tests/test_zoo_is_flaky.py` runs them in separate processes instead.
`tests/test_baseline_on_zoo.py` then runs Flakelab's baseline on every zoo
case and checks that it reports what `zoo/manifest.json` expects, so a change
that breaks the runner shows up as a wrong answer on a known case.

## Roadmap

| Phase | Outcome | Status |
| --- | --- | --- |
| 0 | Foundation, CI and the flaky zoo | Done |
| 1 | Runner and baseline failure rate | Done |
| 2 | Perturbation experiments and verdicts | In progress: test order done |
| 3 | Polluter search with delta debugging | Planned |
| 4 | Report viewer | Planned |
| 5 | Evaluation on real projects, GitHub Action | Planned |
| 6 | Release | Planned |

## License

MIT
