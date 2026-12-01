"""Past-fix memory: mine the repo's own flaky-test fixes from git, index them with SIE.

Retrieval = dense cosine (SIE embed) top-`candidates` → SIE cross-encoder rerank → top-k.
For benchmarks, `search(..., allowed=ancestors(parent_sha))` guarantees a case can never
retrieve its own fix (no leakage).
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

import numpy as np

from .gitutil import git
from .sie_layer import SIEService

COMMIT_MARK = "\x1e@@HH-COMMIT@@"
FIELD_SEP = "\x1f"
PR_RE = re.compile(r"\(#(\d+)\)")
# "flaky", "flakiness", "flake", "deflake" ... but not "flake8"
FLAKY_RE = re.compile(r"(?:de)?flak(?:y|iness|ily|ey|es|ed|ing)\b|\b(?:de)?flake\b(?!8)", re.I)
DIFF_FILE_RE = re.compile(r"^diff --git a/(\S+) b/(\S+)", re.M)


@dataclass
class Fix:
    sha: str
    subject: str
    body: str = ""
    files: list[str] = field(default_factory=list)
    diff: str = ""
    pr: int | None = None
    date: str = ""

    def doc_text(self) -> str:
        files = ", ".join(self.files[:10])
        # ~2k chars keeps bge-m3 fast on CPU while covering subject, rationale and the core of the diff
        return f"{self.subject}\n{self.body.strip()[:600]}\nFiles: {files}\n{self.diff[:1500]}"

    def short(self) -> str:
        pr = f" (#{self.pr})" if self.pr and f"#{self.pr}" not in self.subject else ""
        return f"{self.sha[:10]} {self.subject}{pr}"


def mine_fixes(repo: str | Path, grep: str = "flak", before: str | None = None,
               max_diff: int = 6000, max_count: int | None = None) -> list[Fix]:
    """Commits whose message mentions flakiness (ancestors of `before` if given), newest first."""
    args = ["log", "-i", f"--grep={grep}", "-p", "--no-color", "--no-ext-diff",
            f"--format={COMMIT_MARK}%H{FIELD_SEP}%s{FIELD_SEP}%cI{FIELD_SEP}%b{FIELD_SEP}"]
    if max_count:
        args.append(f"--max-count={max_count}")
    if before:
        args.append(before)
    out = git(repo, *args)
    fixes: list[Fix] = []
    for chunk in out.split(COMMIT_MARK)[1:]:
        parts = chunk.split(FIELD_SEP, 4)
        if len(parts) < 5:
            continue
        sha, subject, date, body, diff = parts
        if not FLAKY_RE.search(subject + "\n" + body):
            continue  # e.g. "flake8" commits
        diff = diff.strip("\n")
        files = sorted({m.group(2) for m in DIFF_FILE_RE.finditer(diff)})
        pr_match = PR_RE.search(subject) or PR_RE.search(body)
        fixes.append(Fix(sha=sha.strip(), subject=subject.strip(), body=body.strip(), files=files,
                         diff=diff[:max_diff], pr=int(pr_match.group(1)) if pr_match else None,
                         date=date.strip()))
    return fixes


class IndexMismatchError(ValueError):
    pass


@dataclass
class Hit:
    fix: Fix
    dense: float
    rerank: float | None = None

    @property
    def score(self) -> float:
        return self.rerank if self.rerank is not None else self.dense


class FixIndex:
    def __init__(self, fixes: list[Fix], vectors: np.ndarray):
        self.fixes = fixes
        self.vectors = vectors

    def __len__(self) -> int:
        return len(self.fixes)

    @classmethod
    def build(cls, fixes: list[Fix], sie: SIEService) -> "FixIndex":
        vectors = sie.embed([f.doc_text() for f in fixes]) if fixes else np.zeros((0, 1), np.float32)
        return cls(fixes, vectors)

    def search(self, query: str, sie: SIEService, k: int = 3, candidates: int = 20,
               rerank: bool = True, allowed: set[str] | None = None,
               exclude: Iterable[str] = ()) -> list[Hit]:
        if not self.fixes:
            return []
        excluded = set(exclude)
        q = sie.embed([query])[0]
        if q.shape[0] != self.vectors.shape[1]:
            raise IndexMismatchError(
                f"index has {self.vectors.shape[1]}-dim vectors but the current SIE embeds to {q.shape[0]} dims; "
                "rebuild it with `heisenhound index` using the same SIE model")
        sims = self.vectors @ q
        order = [i for i in np.argsort(-sims)
                 if self.fixes[i].sha not in excluded and (allowed is None or self.fixes[i].sha in allowed)]
        cand = order[:candidates]
        hits = [Hit(self.fixes[i], float(sims[i])) for i in cand]
        if rerank and len(hits) > 1:
            ranked = sie.rerank(query, [h.fix.doc_text() for h in hits])
            hits = [Hit(hits[i].fix, hits[i].dense, float(s)) for i, s in ranked]
        return hits[:k]

    # ---- persistence -------------------------------------------------------------------
    def save(self, directory: str | Path) -> None:
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "fixes.jsonl", "w", encoding="utf-8") as fh:
            for f in self.fixes:
                fh.write(json.dumps(asdict(f)) + "\n")
        np.save(d / "vectors.npy", self.vectors)

    @classmethod
    def load(cls, directory: str | Path) -> "FixIndex":
        d = Path(directory)
        fixes = [Fix(**json.loads(line)) for line in (d / "fixes.jsonl").read_text(encoding="utf-8").splitlines() if line]
        return cls(fixes, np.load(d / "vectors.npy"))
