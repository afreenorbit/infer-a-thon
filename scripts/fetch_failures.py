"""Fetch real failure text (tracebacks) for benchmark cases from the public GitHub API.

    python scripts/fetch_failures.py bench/cases.draft.yaml --repo dask/distributed

For each case: read the fix PR body, follow the issues it references (Closes/Fixes/xref #N),
and keep ONLY code blocks that look like test failures (tracebacks, `E   ` lines, FAILED lines).
The PR/issue prose is deliberately dropped so the classifier can't read the human's diagnosis.

Unauthenticated GitHub allows 60 requests/hour; set GITHUB_TOKEN for more. Raw JSON is cached
in bench/raw/, so re-running resumes where it stopped.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx
import yaml

RAW = Path("bench/raw")
LOGS = Path("bench/logs")
ISSUE_REF_RE = re.compile(r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|xref|ref|see|supersedes)?\s*#(\d{3,5})", re.I)
FAILURE_HINT_RE = re.compile(r"Traceback|^E\s{2,}|^FAILED |Error\b|Exception\b|assert ", re.M)


class RateLimited(Exception):
    pass


def get(kind: str, repo: str, number: int) -> dict | None:
    RAW.mkdir(parents=True, exist_ok=True)
    cache = RAW / f"{kind}-{number}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "heisenhound-bench"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    path = "pulls" if kind == "pr" else "issues"
    r = httpx.get(f"https://api.github.com/repos/{repo}/{path}/{number}", headers=headers, timeout=30)
    if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
        raise RateLimited(r.headers.get("x-ratelimit-reset"))
    if r.status_code == 404:
        data = {"number": number, "body": "", "missing": True}
    else:
        r.raise_for_status()
        d = r.json()
        data = {"number": number, "title": d.get("title"), "body": d.get("body") or "",
                "html_url": d.get("html_url")}
    cache.write_text(json.dumps(data), encoding="utf-8")
    return data


def failure_blocks(markdown: str) -> list[str]:
    blocks = re.findall(r"```[^\n]*\n(.*?)```", markdown, re.S)
    blocks += re.findall(r"<pre>(.*?)</pre>", markdown, re.S)
    return [b.strip() for b in blocks if FAILURE_HINT_RE.search(b) and len(b.strip()) > 80]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("--repo", default="dask/distributed")
    args = ap.parse_args()
    cases = yaml.safe_load(Path(args.cases).read_text(encoding="utf-8"))
    LOGS.mkdir(parents=True, exist_ok=True)
    found = 0
    try:
        for c in cases:
            out = LOGS / f"{c['id']}.log"
            if out.exists():
                found += 1
                continue
            if not c.get("pr"):
                continue
            pr = get("pr", args.repo, c["pr"])
            sources = [(pr.get("html_url") or f"PR #{c['pr']}", pr.get("body", ""))]
            refs = [int(n) for n in ISSUE_REF_RE.findall(pr.get("body", "")) if int(n) != c["pr"]]
            for n in list(dict.fromkeys(refs))[:2]:
                iss = get("issue", args.repo, n)
                sources.append((iss.get("html_url") or f"issue #{n}", iss.get("body", "")))
            for url, body in sources:
                blocks = failure_blocks(body)
                if blocks:
                    text = "\n\n".join(blocks)[:20000]
                    out.write_text(f"# source: {url}\n{text}\n", encoding="utf-8")
                    found += 1
                    print(f"OK   {c['id']:45s} <- {url}")
                    break
            else:
                print(f"--   {c['id']:45s} no traceback in PR/issue")
    except RateLimited as e:
        wait = int(e.args[0] or 0) - int(time.time())
        print(f"Rate limited; resets in {max(0, wait) // 60} min. Re-run to resume.", file=sys.stderr)
    print(f"{found} cases have failure logs", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
