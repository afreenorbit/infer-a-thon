"""Run the maintainers' own race test from the upstream fix against a fix diff.

    python scripts/judge_upstream_test.py --repo <clean worktree> --fix <fix.diff> --out <json> [--runs 30]

Upstream's fix for test_failed_worker (dask/distributed 69ed0b41, PR #9227) added
`test_failed_worker_before_future_update`, which pins down the library behaviour for this exact race: if the
call happens before the client learns the worker died, it must raise OSError("Unable to contact Actor's worker").
This appends that test (verbatim from the upstream commit) to test_actor.py, applies the fix, runs it N times,
and restores the worktree.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from heisenhound import patcher  # noqa: E402
from heisenhound.config import Settings  # noqa: E402
from heisenhound.runner import run_repeated  # noqa: E402

UPSTREAM = "69ed0b41"
NAME = "test_failed_worker_before_future_update"


def upstream_test(main_repo: Path) -> str:
    src = subprocess.run(["git", "-C", str(main_repo), "show", f"{UPSTREAM}:distributed/tests/test_actor.py"],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout.splitlines()
    start = next(i for i, l in enumerate(src) if l.startswith(f"async def {NAME}")) - 1  # include the decorator
    end = next(i for i in range(start + 2, len(src)) if src[i].startswith(("@", "async def ", "def ")))
    return "\n".join(src[start:end]).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--main-repo", default=str(Path.home() / "heisenhound-work" / "distributed"))
    ap.add_argument("--fix", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--runs", type=int, default=30)
    a = ap.parse_args()
    os.chdir(ROOT)
    s = Settings.from_env()
    repo = Path(a.repo)
    if subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.strip():
        raise SystemExit("worktree not clean")
    test_src = upstream_test(Path(a.main_repo))
    try:
        patcher.apply(repo, Path(a.fix).read_text(encoding="utf-8"))
        f = repo / "distributed" / "tests" / "test_actor.py"
        f.write_text(f.read_text(encoding="utf-8").rstrip() + "\n\n\n" + test_src, encoding="utf-8", newline="")
        st = run_repeated(repo, f"distributed/tests/test_actor.py::{NAME}", a.runs, s.target_python, s.pytest_extra_args)
        res = {"fix": a.fix, "upstream_test": NAME, "upstream_commit": UPSTREAM, "runs": a.runs, "failed": st.bad,
               "ran": st.passed + st.failed + st.errors, "seconds": round(st.seconds),
               "first_failure": st.failures[0].signature_text() if st.failures else ""}
    finally:
        subprocess.run(["git", "-C", str(repo), "checkout", "--", "."], capture_output=True)
    res["restored_clean"] = not subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
