"""Judge a fix diff with the same code-only yardstick, whoever wrote it.

    python scripts/judge_fix.py --repo <clean worktree> --test <nodeid> --fix <fix.diff> --repro <repro.diff> --out <judge.json> [--runs 30] [--sie]

1. cheat checks: policy.check_patch, check_rebinding, check_neutralizes_repro (vs the given reproducer), and with
   --sie the SIE reviewer;
2. run the test N times with the fix alone;
3. apply the reproducer on top (the forced bad timing) and run N times again: does the fix beat the cause?
The worktree is restored at the end. No model decides anything except the optional SIE review, which is reported.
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
from heisenhound.policy import check_neutralizes_repro, check_patch, check_rebinding  # noqa: E402
from heisenhound.runner import run_repeated  # noqa: E402


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", check=check)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--test", required=True)
    ap.add_argument("--fix", required=True)
    ap.add_argument("--repro", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--sie", action="store_true")
    a = ap.parse_args()
    os.chdir(ROOT)
    s = Settings.from_env()
    repo = Path(a.repo)
    fix, repro = Path(a.fix).read_text(encoding="utf-8"), Path(a.repro).read_text(encoding="utf-8")
    if git(repo, "status", "--porcelain").stdout.strip():
        raise SystemExit(f"{repo} has uncommitted changes; start from a clean worktree")
    res: dict = {"test": a.test, "fix": a.fix, "runs": a.runs, "fix_lines": len(fix.splitlines())}

    v = check_patch(fix, protect_repro=False)
    sources = {f: t for f, t in patcher.snapshot(repo, patcher.files_in_diff(fix)).items() if t}
    res["policy"] = {"allowed": v.allowed, "reasons": v.reasons,
                     "rebinding": check_rebinding(fix, sources), "neutralizes_repro": check_neutralizes_repro(fix, repro)}
    if a.sie:
        from heisenhound.guard import review_fix
        from heisenhound.sie_layer import make_sie
        r = review_fix(fix, make_sie(s))
        res["sie_review"] = r.to_dict() if r else None

    def run(label: str) -> dict:
        st = run_repeated(repo, a.test, a.runs, s.target_python, s.pytest_extra_args)
        d = {"failed": st.bad, "ran": st.passed + st.failed + st.errors, "seconds": round(st.seconds),
             "first_failure": st.failures[0].signature_text() if st.failures else ""}
        print(f"{label}: {st.bad}/{a.runs} failed ({st.seconds:.0f}s)", flush=True)
        return d

    try:
        patcher.apply(repo, fix)
        res["fix_alone"] = run("fix alone")
        try:
            patcher.apply(repo, repro)
            res["fix_plus_repro"] = run("fix + reproducer (bad timing forced)")
        except patcher.PatchError as e:
            res["fix_plus_repro"] = {"error": f"reproducer does not apply on top of this fix: {e}"[:400]}
            print(res["fix_plus_repro"]["error"])
    finally:
        git(repo, "checkout", "--", ".", check=False)
        res["restored_clean"] = not git(repo, "status", "--porcelain").stdout.strip()
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
