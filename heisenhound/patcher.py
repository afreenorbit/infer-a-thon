"""Apply / revert unified diffs and manage the work branch — every git command goes
through `policy.check_command` first."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from .config import BRANCH_PREFIX
from .gitutil import GitError, current_branch, git
from .policy import PROTECTED_BRANCHES, check_command


# A line-number gutter an LLM copied from a prompt, e.g. "6031 | code" or "6036.1|code"
GUTTER_RE = re.compile(r"^\s*\d+(?:\.\d+)?\s?\| ?")


class PatchError(RuntimeError):
    pass


class PolicyError(RuntimeError):
    pass


def _guarded_git(repo: str | Path, *args: str, identity: bool = False) -> str:
    verdict = check_command(["git", *args], current_branch(repo))
    if not verdict.allowed:
        raise PolicyError(verdict.reason)
    return git(repo, *args, identity=identity)


def branch_name(test_name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", test_name).strip("-") or "test"
    return f"{BRANCH_PREFIX}{slug}"


def ensure_work_branch(repo: str | Path, name: str) -> str:
    """Create a fresh work branch from the current HEAD. If `name` exists (an earlier run), use
    `name-2`, `name-3`, ... — never switch into an old branch, which may not even share our base."""
    if name in PROTECTED_BRANCHES:
        raise PolicyError(f"refusing to work on {name}")
    if current_branch(repo) == name:
        return name
    candidate, n = name, 1
    while git(repo, "branch", "--list", candidate).strip():
        n += 1
        candidate = f"{name}-{n}"
    _guarded_git(repo, "switch", "-c", candidate)
    return candidate


def files_in_diff(diff: str) -> list[str]:
    files = re.findall(r"^\+\+\+ b/(\S+)", diff, re.M)
    return sorted(set(files))


def _normalize(diff: str) -> str:
    diff = diff.replace("\r\n", "\n")
    return diff if diff.endswith("\n") else diff + "\n"


def _git_apply(repo: str | Path, diff: str, reverse: bool = False) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False, encoding="utf-8", newline="\n") as fh:
        fh.write(_normalize(diff))
        path = fh.name
    flags = ["--recount", "--whitespace=nowarn"] + (["-R"] if reverse else [])
    try:
        _guarded_git(repo, "apply", "--check", *flags, path)
        _guarded_git(repo, "apply", *flags, path)
    except GitError as e:
        raise PatchError(str(e)) from e
    finally:
        Path(path).unlink(missing_ok=True)


def apply(repo: str | Path, diff: str, fuzzy: bool = True) -> list[str]:
    """Apply a unified diff; returns the touched files. Raises PatchError if it doesn't apply.

    `git apply --recount` first; if that fails (LLM hunks often have wrong line numbers or
    slightly-off whitespace) fall back to `fuzzy_apply`, which locates each hunk by content."""
    if not diff.strip():
        raise PatchError("empty diff")
    try:
        _git_apply(repo, diff)
    except PatchError as git_err:
        if not fuzzy:
            raise
        try:
            return fuzzy_apply(repo, diff)
        except PatchError as fz_err:
            raise PatchError(f"{git_err}\nfuzzy apply: {fz_err}") from fz_err
    return files_in_diff(diff)


def _parse_patch(diff: str) -> list[tuple[str, bool, list[list[str]]]]:
    """[(path, is_new_file, hunks)] where each hunk is its raw body lines."""
    files: list[tuple[str, bool, list[list[str]]]] = []
    lines = diff.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old = line[4:].split("\t")[0].strip()
            new = lines[i + 1][4:].split("\t")[0].strip()
            path = new[2:] if new.startswith("b/") else new
            files.append((path, old == "/dev/null", []))
            i += 2
            continue
        if line.startswith("@@") and files:
            files[-1][2].append([])
            i += 1
            continue
        if files and files[-1][2] and (line[:1] in (" ", "+", "-") or line == ""):
            files[-1][2][-1].append(line[:1] + GUTTER_RE.sub("", line[1:], count=1) if line else line)
        i += 1
    for _, _, hunks in files:  # drop trailing blank lines that are just the end of the text
        for h in hunks:
            while h and h[-1] == "":
                h.pop()
    return files


def _find(haystack: list[str], needle: list[str]) -> int:
    if not needle:
        return len(haystack)
    for norm in (lambda s: s, lambda s: s.rstrip(), lambda s: s.strip()):
        n = [norm(x) for x in needle]
        h = [norm(x) for x in haystack]
        for i in range(len(h) - len(n) + 1):
            if h[i:i + len(n)] == n:
                return i
    return -1


def fuzzy_apply(repo: str | Path, diff: str) -> list[str]:
    """Content-addressed patch application. All-or-nothing across files."""
    parsed = _parse_patch(diff)
    if not parsed or not any(h for _, _, h in parsed):
        raise PatchError("no hunks found in diff")
    new_contents: dict[str, str] = {}
    for path, is_new, hunks in parsed:
        p = Path(repo) / path
        if not is_new and not p.exists():
            raise PatchError(f"{path} does not exist")
        text = new_contents.get(path, p.read_text(encoding="utf-8") if p.exists() else "")
        trailing_nl = text.endswith("\n") or not text
        lines = text.split("\n")
        if trailing_nl and lines and lines[-1] == "":
            lines.pop()
        for h in hunks:
            old = [l[1:] if l else "" for l in h if l[:1] in (" ", "-") or l == ""]
            new = [l[1:] if l else "" for l in h if l[:1] in (" ", "+") or l == ""]
            at = _find(lines, old)
            if at < 0:
                first = next((x for x in old if x.strip()), "")
                raise PatchError(f"hunk does not match {path} (looking for: {first.strip()[:80]!r})")
            lines[at:at + len(old)] = new
        new_contents[path] = "\n".join(lines) + ("\n" if trailing_nl else "")
    for path, content in new_contents.items():
        p = Path(repo) / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")
    return sorted(new_contents)


def revert(repo: str | Path, diff: str) -> None:
    _git_apply(repo, diff, reverse=True)


# ------------------------------------------------------------------------------------------
# Snapshots: robust "undo" without reverse-applying diffs whose context may have moved
# ------------------------------------------------------------------------------------------

Snapshot = dict[str, "str | None"]  # path -> content (None = file absent)


def snapshot(repo: str | Path, files: list[str]) -> Snapshot:
    snap: Snapshot = {}
    for f in files:
        p = Path(repo) / f
        snap[f] = p.read_text(encoding="utf-8") if p.exists() else None
    return snap


def head_snapshot(repo: str | Path, files: list[str]) -> Snapshot:
    snap: Snapshot = {}
    for f in files:
        try:
            snap[f] = git(repo, "show", f"HEAD:{f}")
        except GitError:
            snap[f] = None
    return snap


def restore(repo: str | Path, snap: Snapshot) -> None:
    for f, content in snap.items():
        p = Path(repo) / f
        if content is None:
            p.unlink(missing_ok=True)
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8", newline="")


def _merge_file(current: str, base: str, other: str) -> tuple[str, int]:
    """3-way merge: apply the change base→other onto current (git merge-file)."""
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for name, text in (("current", current), ("base", base), ("other", other)):
            p = Path(d) / name
            p.write_text(text, encoding="utf-8", newline="")
            paths.append(str(p))
        proc = subprocess.run(["git", "merge-file", "-p", *paths], capture_output=True)
    return proc.stdout.decode("utf-8", "replace"), proc.returncode


def remove_layer(repo: str | Path, clean: Snapshot, layered: Snapshot) -> None:
    """Remove the change clean→layered (e.g. the reproducer) from the working tree while keeping
    everything added on top of it (e.g. the fix), using a 3-way merge per file."""
    for f, layer_content in layered.items():
        p = Path(repo) / f
        now = p.read_text(encoding="utf-8") if p.exists() else None
        base = clean.get(f)
        if now == layer_content:          # nothing on top: plain restore
            restore(repo, {f: base})
            continue
        if base is None or layer_content is None or now is None:
            raise PatchError(f"cannot separate reproducer from fix in {f} (file added/removed)")
        merged, conflicts = _merge_file(base, layer_content, now)
        if conflicts:
            raise PatchError(f"fix and reproducer overlap in {f}; keep the fix away from repro lines")
        restore(repo, {f: merged})


def working_diff(repo: str | Path) -> str:
    return git(repo, "diff", "--no-color")


def has_identity(repo: str | Path) -> bool:
    return bool(git(repo, "config", "user.name", check=False).strip())


def commit(repo: str | Path, message: str, files: list[str] | None = None) -> str:
    branch = current_branch(repo)
    if branch in PROTECTED_BRANCHES:
        raise PolicyError(f"committing on {branch} is blocked")
    _guarded_git(repo, "add", *(files or ["-A"]))
    _guarded_git(repo, "commit", "-q", "-m", message, identity=not has_identity(repo))
    return git(repo, "rev-parse", "HEAD").strip()
