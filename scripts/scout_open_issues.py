"""Find real, *currently unfixed* flaky tests: open "flaky test" issues of the target repo whose
test still exists on main and whose body contains a CI traceback.

    python scripts/scout_open_issues.py --repo dask/distributed --count 20 --limit 12

For each candidate: saves the traceback to bench/real/issue_<N>/ci.log, runs the test N times on a
worktree of the target repo's current HEAD (never on the main checkout itself), and records the
result in bench/results/scout_open_issues.json. Cached GitHub responses live in bench/raw/.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import httpx

from heisenhound.config import Settings
from heisenhound.gitutil import git
from heisenhound.logparse import parse_log
from heisenhound.runner import run_repeated

RAW = Path("bench/raw")
OUT = Path("bench/results/scout_open_issues.json")
TEST_RE = re.compile(r"(?:(distributed/[\w/]+\.py)::)?(test_\w+)")


def open_flaky_issues(repo: str) -> list[dict]:
    RAW.mkdir(parents=True, exist_ok=True)
    cache = RAW / "open_flaky_issues.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    r = httpx.get(f"https://api.github.com/repos/{repo}/issues",
                  params={"labels": "flaky test", "state": "open", "per_page": 100},
                  headers={"User-Agent": "heisenhound-bench"}, timeout=30)
    r.raise_for_status()
    data = [{"number": i["number"], "title": i["title"], "body": i.get("body") or "",
             "html_url": i["html_url"]} for i in r.json()]
    cache.write_text(json.dumps(data), encoding="utf-8")
    return data


def traceback_block(body: str) -> str:
    for block in re.findall(r"```[^\n]*\n(.*?)```", body, re.S):
        if re.search(r"^E\s|Traceback|FAILED ", block, re.M) and len(block) > 80:
            return block
    return ""


def locate(target: Path, title: str, body: str) -> str | None:
    for path, name in TEST_RE.findall(title + "\n" + body[:3000]):
        if path and (target / path).is_file() and re.search(rf"def {name}\b", (target / path).read_text(encoding="utf-8")):
            return f"{path}::{name}"
        hits = git(target, "grep", "-l", f"def {name}\\b", "--", "distributed/*.py", check=False).split()
        if len(hits) == 1:
            return f"{hits[0]}::{name}"
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="dask/distributed")
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--skip", default="ucx,tls,gpu,ssh,cuda", help="title keywords to skip")
    args = ap.parse_args()
    s = Settings.from_env()
    target = Path(s.target_repo).resolve()
    wt = target.parent / "wt" / "open-issues"
    if not wt.exists():
        git(target, "worktree", "add", "--detach", str(wt), "HEAD")
    results = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    tried = 0
    for issue in open_flaky_issues(args.repo):
        key = str(issue["number"])
        if key in results or any(k in issue["title"].lower() for k in args.skip.split(",")):
            continue
        tb = traceback_block(issue["body"])
        nodeid = locate(wt, issue["title"], issue["body"]) if tb else None
        if not (tb and nodeid and parse_log(tb)):
            continue
        d = Path(f"bench/real/issue_{key}")
        d.mkdir(parents=True, exist_ok=True)
        (d / "ci.log").write_text(f"# source: {issue['html_url']} (open, unfixed upstream)\n{tb}",
                                  encoding="utf-8", newline="\n")
        stats = run_repeated(wt, nodeid, args.count, s.target_python, s.pytest_extra_args, timeout_s=900)
        results[key] = {"issue": issue["html_url"], "title": issue["title"], "nodeid": nodeid,
                        "ci_exception": parse_log(tb)[0].exception, **stats.to_dict()}
        local = [f.exception for f in stats.failures]
        print(f"#{key:5s} {nodeid:80s} {stats.short():32s} ran={stats.ran} CI={results[key]['ci_exception']} local={local[:2]}", flush=True)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
        tried += 1
        if tried >= args.limit:
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
