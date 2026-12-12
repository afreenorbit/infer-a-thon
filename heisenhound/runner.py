"""Run one test N times with pytest-repeat and turn the output into numbers.

Two speed-ups, both off unless asked for by the caller:
* a `StopRule` ends a batch as soon as its verdict can no longer change (a fix that already failed once, a reproducer
  that already passed too often). Accepting still needs every planned run, so no verdict changes.
* `workers > 1` runs the repetitions in parallel (pytest-xdist `-n`; one process per run for JS/Java)."""

from __future__ import annotations

import math
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

from .logparse import Failure, parse_log, summarize_counts, tail


@dataclass(frozen=True)
class StopRule:
    """Stop a batch once more than `max_bad` runs failed, or more than `max_pass` runs passed."""
    max_bad: int | None = None
    max_pass: int | None = None

    def hit(self, passed: int, bad: int) -> bool:
        return (self.max_bad is not None and bad > self.max_bad) or (self.max_pass is not None and passed > self.max_pass)

    @classmethod
    def for_fix(cls) -> "StopRule":
        """A fix must pass every run: the first failure decides."""
        return cls(max_bad=0)

    @classmethod
    def for_reproducer(cls, count: int, threshold: float) -> "StopRule":
        """A reproducer needs >= threshold of `count` runs to fail; once more than count - need passed, it cannot."""
        need = math.ceil(threshold * count - 1e-9)
        return cls(max_pass=count - need)


@dataclass
class RunStats:
    nodeid: str
    count: int
    passed: int = 0
    failed: int = 0
    errors: int = 0
    reruns: int = 0  # attempts a rerun plugin retried (flaky markers): each one is a hidden failure
    seconds: float = 0.0
    failures: list[Failure] = field(default_factory=list)
    output_tail: str = ""
    timed_out: bool = False
    planned: int = 0            # runs asked for; `count` is what actually ran (smaller when stopped early)
    stopped_early: bool = False
    workers: int = 1

    @property
    def bad(self) -> int:
        return self.failed + self.errors + self.reruns

    @property
    def attempts(self) -> int:
        return self.count + self.reruns

    @property
    def fail_rate(self) -> float:
        return self.bad / self.attempts if self.attempts else 0.0

    @property
    def ran(self) -> int:
        return self.passed + self.failed + self.errors

    def short(self) -> str:
        extra = " TIMEOUT" if self.timed_out else ""
        hidden = f" incl. {self.reruns} hidden by reruns" if self.reruns else ""
        early = f", stopped early of {self.planned}" if self.stopped_early else ""
        par = f", {self.workers} in parallel" if self.workers > 1 else ""
        return f"{self.bad}/{self.attempts} failed{hidden}{early} ({self.seconds:.0f}s{par}){extra}"

    def to_dict(self) -> dict:
        return {"nodeid": self.nodeid, "count": self.count, "passed": self.passed, "failed": self.failed,
                "errors": self.errors, "reruns": self.reruns, "seconds": round(self.seconds, 2), "fail_rate": round(self.fail_rate, 3),
                "timed_out": self.timed_out, "planned": self.planned or self.count, "stopped_early": self.stopped_early,
                "workers": self.workers, "failures": [f.to_dict() for f in self.failures[:3]]}


class TestRunner(Protocol):
    def run(self, nodeid: str, count: int) -> RunStats: ...  # runners may also accept `stop: StopRule | None`


def build_command(python: str, nodeid: str, count: int, extra_args: Sequence[str] = ()) -> list[str]:
    return [python, "-m", "pytest", nodeid, f"--count={count}", "-p", "no:cacheprovider",
            "-rfE", "--tb=short", "-q", "--color=no", *extra_args]


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill pytest AND everything it spawned (dask workers, nannies). Killing only the parent leaves
    children holding the output pipes open, so reading them blocks for as long as they live."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _run_with_tree_kill(cmd: list[str], repo, env: dict, timeout_s: float) -> tuple[str, bool]:
    kwargs: dict = {"cwd": str(repo), "env": env, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return out.decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, _ = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            out = b""
        return (out or b"").decode("utf-8", "replace"), True


def run_repeated(repo: str | Path, nodeid: str, count: int, python: str = "python",
                 extra_args: Sequence[str] = (), timeout_s: float = 1800,
                 env: dict[str, str] | None = None, stop: StopRule | None = None, workers: int = 1) -> RunStats:
    extra = list(extra_args)
    if stop and stop.max_bad is not None:
        extra.append(f"--maxfail={stop.max_bad + 1}")  # pytest has no "max passes"; max_pass is ignored here
    if workers > 1:
        extra += ["-n", str(workers)]  # pytest-xdist
    cmd = build_command(python, nodeid, count, extra)
    full_env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    t = time.perf_counter()
    timed_out = False
    out, timed_out = _run_with_tree_kill(cmd, repo, full_env, timeout_s)
    seconds = time.perf_counter() - t
    counts = summarize_counts(out)
    stats = RunStats(nodeid=nodeid, count=count, passed=counts["passed"], failed=counts["failed"],
                     errors=counts["error"], reruns=counts.get("rerun", 0), seconds=seconds, failures=parse_log(out),
                     output_tail=tail(out, 80), timed_out=timed_out)
    if timed_out:
        stats.failed = max(stats.failed, count - stats.passed - stats.errors)
    stats.planned, stats.workers = count, workers
    if stop and not timed_out and 0 < stats.ran < count and stop.hit(stats.passed, stats.bad):
        stats.count, stats.stopped_early = stats.ran, True
    return stats


class PytestRunner:
    """Concrete runner bound to a repo + interpreter (what the agent uses)."""

    def __init__(self, repo: str | Path, python: str = "python", extra_args: Sequence[str] = (),
                 timeout_s: float = 1800, env: dict[str, str] | None = None, workers: int = 1):
        self.repo, self.python, self.extra_args = Path(repo), python, list(extra_args)
        self.timeout_s, self.env, self.workers = timeout_s, env, workers
        self.history: list[RunStats] = []

    def run(self, nodeid: str, count: int, stop: StopRule | None = None) -> RunStats:
        stats = run_repeated(self.repo, nodeid, count, self.python, self.extra_args, self.timeout_s, self.env,
                             stop=stop, workers=self.workers)
        self.history.append(stats)
        return stats


def calibrate_count(single_run_s: float, budget_s: float = 300, minimum: int = 30, maximum: int = 200) -> int:
    """How many repetitions fit in the time budget (never fewer than `minimum`)."""
    if single_run_s <= 0:
        return maximum
    return int(max(minimum, min(maximum, budget_s // single_run_s)))
