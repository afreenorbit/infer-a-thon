"""Which benchmark cases are flaky *on this machine*? Run each pre-fix test N times.

    python scripts/scout_repro.py bench/cases.yaml --ids steal_twice,memory --count 30

Each case runs in its own git worktree at `parent_sha` (the main checkout is never touched).
Local failure output is saved to bench/logs/<id>.local.log (a real failure log for the case),
and a summary goes to bench/results/scout.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from heisenhound.config import Settings
from heisenhound.gitutil import git
from heisenhound.runner import run_repeated


def worktree(repo: Path, case_id: str, sha: str) -> Path:
    wt = repo.parent / "wt" / case_id
    if not wt.exists():
        git(repo, "worktree", "add", "--detach", str(wt), sha)
    return wt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("--ids", default="")
    ap.add_argument("--count", type=int, default=30)
    ap.add_argument("--timeout", type=float, default=900)
    args = ap.parse_args()
    s = Settings.from_env()
    repo = Path(s.target_repo).resolve()
    cases = yaml.safe_load(Path(args.cases).read_text(encoding="utf-8"))
    wanted = set(filter(None, args.ids.split(",")))
    out_path = Path("bench/results/scout.json")
    results = json.loads(out_path.read_text()) if out_path.exists() else {}
    for c in cases:
        if wanted and c["id"] not in wanted:
            continue
        wt = worktree(repo, c["id"], c["parent_sha"])
        stats = run_repeated(wt, c["nodeid"], args.count, s.target_python, s.pytest_extra_args,
                             timeout_s=args.timeout)
        results[c["id"]] = {"nodeid": c["nodeid"], "parent_sha": c["parent_sha"], **stats.to_dict()}
        if stats.bad:
            Path(f"bench/logs/{c['id']}.local.log").write_text(
                f"# source: local run of pre-fix {c['parent_sha'][:10]} ({stats.short()})\n" + stats.output_tail,
                encoding="utf-8")
        print(f"{c['id']:40s} {stats.short()}  ran={stats.ran}", flush=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
