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
    reruns: int = 0  # attempts a rerun plugin retried (flaky markers): each one is a hidden failure
    seconds: float = 0.0
    failures: list[Failure] = field(default_factory=list)
    output_tail: str = ""
    timed_out: bool = False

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
        return f"{self.bad}/{self.attempts} failed{hidden} ({self.seconds:.0f}s){extra}"

    def to_dict(self) -> dict:
        return {"nodeid": self.nodeid, "count": self.count, "passed": self.passed, "failed": self.failed,
                "errors": self.errors, "reruns": self.reruns, "seconds": round(self.seconds, 2), "fail_rate": round(self.fail_rate, 3),
                "timed_out": self.timed_out, "failures": [f.to_dict() for f in self.failures[:3]]}


class TestRunner(Protocol):
    def run(self, nodeid: str, count: int) -> RunStats: ...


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
                 env: dict[str, str] | None = None) -> RunStats:
    cmd = build_command(python, nodeid, count, extra_args)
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
