"""Live demo in about 30 seconds, with the real y/N approval prompt.

    python scripts/demo_live.py            # replayed AI answers + offline stand-in for SIE: no keys, no cost
    python scripts/demo_live.py --claude   # real Claude writes the reproducer and fix (needs CLAUDE_API_KEY, ~$0.05)
    python scripts/demo_live.py --sie      # real SIE calls (needs SIE_API_KEY)

It copies the toy repo (tests/toy_repo: a seeded flaky test that waits 50 ms for a job that
sometimes takes 200 ms) into a temp folder, makes it a fresh git repo, records a "CI log" from a
failing run, and then runs the normal `heisenhound run` command on it. Nothing outside the temp
folder is changed. The prompt at the end is the real approval gate: type y or n.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOY = ROOT / "tests" / "toy_repo"
sys.path.insert(0, str(ROOT / "tests"))
from toy_patches import FIX, REPRO  # noqa: E402  (the same diffs the offline tests replay)

NODEID = "test_toy.py::test_flaky"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", *args],
                   cwd=repo, check=True, capture_output=True)


def main() -> int:
    use_claude = "--claude" in sys.argv
    use_sie = "--sie" in sys.argv
    work = Path(tempfile.mkdtemp(prefix="hh-demo-"))
    repo = work / "toy"
    shutil.copytree(TOY, repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "toy project")

    # A "CI log": one run of the test on the slow path, which is what a failed CI run looks like.
    env = {**os.environ, "TOY_DELAY": "1"}
    ci = subprocess.run([sys.executable, "-m", "pytest", NODEID, "-q", "--tb=short", "-p", "no:cacheprovider"],
                        cwd=repo, env=env, capture_output=True, text=True)
    log = work / "ci.log"
    log.write_text(ci.stdout + ci.stderr, encoding="utf-8")

    cmd = [sys.executable, "-m", "heisenhound.cli", "run", str(log), "--test", NODEID, "--repo", str(repo),
           "--python", sys.executable, "--runs", "20",
           "--out", str(work / "report.json")]
    if not use_sie:
        cmd.append("--offline")
    if not use_claude:
        (work / "repro.diff").write_text(REPRO, encoding="utf-8")
        (work / "fix.diff").write_text(FIX, encoding="utf-8")
        cmd += ["--replay", str(work / "repro.diff"), "--replay", str(work / "fix.diff")]

    print(f"toy project copied to {repo}")
    print(f"CI log recorded: {log}\n", flush=True)
    run_env = {**os.environ, "PYTHONUTF8": "1", "PYTEST_EXTRA_ARGS": "-p no:randomly"}
    code = subprocess.call(cmd, cwd=work, env=run_env)
    print("\nbranches in the toy repo now:", flush=True)
    subprocess.call(["git", "branch", "--list"], cwd=repo)
    return code


if __name__ == "__main__":
    raise SystemExit(main())


