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


def get_comments(repo: str, number: int) -> list[str]:
    """Comment bodies of an issue or PR (the issues endpoint serves both), cached in bench/raw/."""
    RAW.mkdir(parents=True, exist_ok=True)
    cache = RAW / f"comments-{number}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "heisenhound-bench"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    r = httpx.get(f"https://api.github.com/repos/{repo}/issues/{number}/comments",
                  params={"per_page": 100}, headers=headers, timeout=30)
    if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
        raise RateLimited(r.headers.get("x-ratelimit-reset"))
    bodies = [] if r.status_code == 404 else [c.get("body") or "" for c in r.json()]
    cache.write_text(json.dumps(bodies), encoding="utf-8")
    return bodies


def test_name_of(nodeid: str) -> str:
    """`a/b.py::test_x[p]` -> `test_x`."""
    return nodeid.split("::")[-1].split("[")[0]


SOURCE_LINE_RE = re.compile(r"^>\s+(\S.*?)\s*$", re.M)


def block_matches_test(block: str, test_name: str, test_file: str = "", test_source: str = "") -> bool:
    """A comment block belongs to the case if it names the test, or if it names the test's file and
    every pytest `>` source line in it occurs in the test's source at the pre-fix commit."""
    if test_name and test_name in block:
        return True
    # `>   ???` is pytest's placeholder for source it couldn't read (compiled code): not a test line
    lines = [l for l in SOURCE_LINE_RE.findall(block.replace("\r", "")) if l.strip("?")]
    if not (test_file and test_source and lines):
        return False
    if test_file.rsplit("/", 1)[-1] not in block.replace("\\", "/"):
        return False
    norm = lambda s: " ".join(s.split())
    src = norm(test_source)
    return all(norm(l) in src for l in lines)


def comment_failure_blocks(bodies: list[str], test_name: str, test_file: str = "",
                           test_source: str = "") -> list[str]:
    """Failure blocks from comments that belong to the failing test (`block_matches_test`). Comments often
    paste other tests' CI failures, so unmatched blocks are dropped. Prose is dropped, as for bodies."""
    return [b for body in bodies for b in failure_blocks(body)
            if block_matches_test(b, test_name, test_file, test_source)]


def failure_blocks(markdown: str) -> list[str]:
    blocks = re.findall(r"```[^\n]*\n(.*?)```", markdown, re.S)
    blocks += re.findall(r"<pre>(.*?)</pre>", markdown, re.S)
    return [b.strip() for b in blocks if FAILURE_HINT_RE.search(b) and len(b.strip()) > 80]


def write_log(out: Path, source: str, text: str) -> None:
    """Write `# source: ...` + the failure text with LF line endings on every OS. GitHub bodies carry CRLF,
    and `write_text` on Windows turns each LF into CRLF again; that left CR-CR-LF in a committed log."""
    body = f"# source: {source}\n{text}\n".replace("\r\n", "\n").replace("\r", "\n")
    out.write_bytes(body.encode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("--repo", default="dask/distributed")
    ap.add_argument("--comments", action="store_true",
                    help="also search PR/issue comments (blocks must belong to the failing test)")
    ap.add_argument("--source-repo", default="",
                    help="local checkout of --repo; lets a comment block match by the test's pre-fix source lines")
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
            numbers = [c["pr"]] + list(dict.fromkeys(refs))[:2]
            for url, body in sources:
                blocks = failure_blocks(body)
                if blocks:
                    text = "\n\n".join(blocks)[:20000]
                    write_log(out, url, text)
                    found += 1
                    print(f"OK   {c['id']:45s} <- {url}")
                    break
            else:
                hit = None
                if args.comments:
                    nodeid = c.get("nodeid", "")
                    name, tfile = test_name_of(nodeid), nodeid.split("::")[0]
                    tsrc = ""
                    if args.source_repo and c.get("parent_sha") and "::" in nodeid:
                        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
                        from heisenhound.bench import source_at
                        tsrc = source_at(args.source_repo, c["parent_sha"], tfile, name)
                    for n, (url, _) in zip(numbers, sources):
                        blocks = comment_failure_blocks(get_comments(args.repo, n), name, tfile, tsrc)
                        if blocks:
                            hit = (f"{url} (comments)", blocks)
                            break
                if hit:
                    write_log(out, hit[0], "\n\n".join(hit[1])[:20000])
                    found += 1
                    print(f"OK   {c['id']:45s} <- {hit[0]}")
                else:
                    print(f"--   {c['id']:45s} no traceback in PR/issue" + (" or comments" if args.comments else ""))
    except RateLimited as e:
        wait = int(e.args[0] or 0) - int(time.time())
        print(f"Rate limited; resets in {max(0, wait) // 60} min. Re-run to resume.", file=sys.stderr)
    print(f"{found} cases have failure logs", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
