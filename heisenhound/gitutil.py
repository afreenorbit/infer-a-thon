"""Thin, explicit wrappers around the git CLI (no GitPython dependency)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

GIT_ENV = {
    "GIT_AUTHOR_NAME": "heisenhound",
    "GIT_AUTHOR_EMAIL": "heisenhound@localhost",
    "GIT_COMMITTER_NAME": "heisenhound",
    "GIT_COMMITTER_EMAIL": "heisenhound@localhost",
}


class GitError(RuntimeError):
    pass


def git(repo: str | Path, *args: str, input: str | None = None, check: bool = True,
        identity: bool = False) -> str:
    """Run `git -C repo args...` and return stdout (utf-8, errors replaced)."""
    env = dict(os.environ)
    if identity:
        for k, v in GIT_ENV.items():
            env.setdefault(k, v)
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=off", "-C", str(repo), *args],
        input=input.encode("utf-8") if input is not None else None,
        capture_output=True, env=env,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(f"git {' '.join(args[:3])} failed ({proc.returncode}): {err}")
    return out


def current_branch(repo: str | Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()


def head_sha(repo: str | Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def is_clean(repo: str | Path) -> bool:
    return git(repo, "status", "--porcelain", "--untracked-files=no").strip() == ""


def ancestors(repo: str | Path, rev: str) -> set[str]:
    return set(git(repo, "rev-list", rev).split())
