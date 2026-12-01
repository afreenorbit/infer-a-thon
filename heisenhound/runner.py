"""Run one test N times with pytest-repeat and turn the output into numbers."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

from .logparse import Failure, parse_log, summarize_counts, tail


@dataclass
class RunStats:
    nodeid: str
    count: int
    passed: int = 0
    failed: int = 0
    errors: int = 0
    seconds: float = 0.0
    failures: list[Failure] = field(default_factory=list)
    output_tail: str = ""
    timed_out: bool = False

    @property
    def bad(self) -> int:
        return self.failed + self.errors

    @property
    def fail_rate(self) -> float:
        return self.bad / self.count if self.count else 0.0

    @property
    def ran(self) -> int:
        return self.passed + self.bad

    def short(self) -> str:
        extra = " TIMEOUT" if self.timed_out else ""
        return f"{self.bad}/{self.count} failed ({self.seconds:.0f}s){extra}"

    def to_dict(self) -> dict:
        return {"nodeid": self.nodeid, "count": self.count, "passed": self.passed, "failed": self.failed,
                "errors": self.errors, "seconds": round(self.seconds, 2), "fail_rate": round(self.fail_rate, 3),
                "timed_out": self.timed_out, "failures": [f.to_dict() for f in self.failures[:3]]}


class TestRunner(Protocol):
    def run(self, nodeid: str, count: int) -> RunStats: ...


def build_command(python: str, nodeid: str, count: int, extra_args: Sequence[str] = ()) -> list[str]:
    return [python, "-m", "pytest", nodeid, f"--count={count}", "-p", "no:cacheprovider",
            "-rfE", "--tb=short", "-q", "--color=no", *extra_args]


def run_repeated(repo: str | Path, nodeid: str, count: int, python: str = "python",
                 extra_args: Sequence[str] = (), timeout_s: float = 1800,
                 env: dict[str, str] | None = None) -> RunStats:
    cmd = build_command(python, nodeid, count, extra_args)
    full_env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    t = time.perf_counter()
    timed_out = False
    try:
        proc = subprocess.run(cmd, cwd=str(repo), capture_output=True, env=full_env, timeout=timeout_s)
        out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        timed_out = True
        out = (e.stdout or b"").decode("utf-8", "replace") + (e.stderr or b"").decode("utf-8", "replace")
    seconds = time.perf_counter() - t
    counts = summarize_counts(out)
    stats = RunStats(nodeid=nodeid, count=count, passed=counts["passed"], failed=counts["failed"],
                     errors=counts["error"], seconds=seconds, failures=parse_log(out),
                     output_tail=tail(out, 80), timed_out=timed_out)
    if timed_out:
        stats.failed = max(stats.failed, count - stats.passed - stats.errors)
    return stats


class PytestRunner:
    """Concrete runner bound to a repo + interpreter (what the agent uses)."""

    def __init__(self, repo: str | Path, python: str = "python", extra_args: Sequence[str] = (),
                 timeout_s: float = 1800, env: dict[str, str] | None = None):
        self.repo, self.python, self.extra_args = Path(repo), python, list(extra_args)
        self.timeout_s, self.env = timeout_s, env
        self.history: list[RunStats] = []

    def run(self, nodeid: str, count: int) -> RunStats:
        stats = run_repeated(self.repo, nodeid, count, self.python, self.extra_args, self.timeout_s, self.env)
        self.history.append(stats)
        return stats


def calibrate_count(single_run_s: float, budget_s: float = 300, minimum: int = 30, maximum: int = 200) -> int:
    """How many repetitions fit in the time budget (never fewer than `minimum`)."""
    if single_run_s <= 0:
        return maximum
    return int(max(minimum, min(maximum, budget_s // single_run_s)))
