"""Draft bench/cases.yaml from the target repo's flaky-fix commits.

    python scripts/mine_cases.py ../distributed --since 2023-01-01 > bench/cases.draft.yaml

For each commit it guesses the failing test nodeid (backticked/`test_*` names in the subject,
located in the files the commit touched or in the test tree). The cause label and failure log
must be filled in by a human (see bench/README.md).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

from heisenhound.gitutil import git
from heisenhound.history import mine_fixes

TEST_NAME_RE = re.compile(r"\b(test_\w+)")


def locate_test(repo: Path, name: str, files: list[str], sha: str) -> str | None:
    cands = [f for f in files if "/tests/" in f and f.endswith(".py")]
    for f in cands:
        try:
            src = git(repo, "show", f"{sha}^:{f}")
        except Exception:
            continue
        if re.search(rf"def {name}\b", src):
            return f"{f}::{name}"
    out = git(repo, "grep", "-l", f"def {name}\\b", f"{sha}^", "--", "*.py", check=False)
    for line in out.splitlines():
        path = line.split(":", 1)[1] if ":" in line else line
        return f"{path}::{name}"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--since", default="2023-01-01")
    args = ap.parse_args()
    repo = Path(args.repo)
    drafts = []
    for fx in mine_fixes(repo):
        if fx.date[:10] < args.since:
            continue
        names = list(dict.fromkeys(TEST_NAME_RE.findall(fx.subject + " " + fx.body[:400])))
        nodeid = None
        for name in names:
            nodeid = locate_test(repo, name, fx.files, fx.sha)
            if nodeid:
                break
        if not nodeid:
            continue
        parent = git(repo, "rev-parse", f"{fx.sha}^").strip()
        case_id = nodeid.split("::")[-1].removeprefix("test_")[:40]
        if any(d["id"] == case_id for d in drafts):
            case_id = f"{case_id}-{fx.pr}"
        drafts.append({"id": case_id, "pr": fx.pr,
                       "fix_sha": fx.sha, "parent_sha": parent, "nodeid": nodeid, "cause": "TODO",
                       "subject": fx.subject, "date": fx.date[:10]})
    yaml.safe_dump(drafts, sys.stdout, sort_keys=False, width=120)
    print(f"# {len(drafts)} drafts", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
