"""Source-code context for the LLM: the failing test (with decorators) and code around frames."""

from __future__ import annotations

import ast
from pathlib import Path

from .logparse import Failure


def numbered(lines: list[str], start: int) -> str:
    """Source verbatim, no line-number gutter (LLMs copy gutters into their diffs); headings carry the range."""
    return "\n".join(lines)


def resolve_path(repo: str | Path, path: str) -> str | None:
    """Map a CI path (possibly absolute, e.g. /home/runner/work/x/x/pkg/a.py) to a repo path."""
    repo = Path(repo)
    parts = path.replace("\\", "/").split("/")
    for i in range(len(parts)):
        cand = "/".join(parts[i:])
        if cand and (repo / cand).is_file():
            return cand
    return None


def find_test_source(repo: str | Path, test_file: str, test_name: str) -> tuple[int, int, str] | None:
    """(start_line, end_line, source) of `test_name` including decorators, or None."""
    p = Path(repo) / test_file
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == test_name:
            start = min([d.lineno for d in node.decorator_list] + [node.lineno])
            end = node.end_lineno or node.lineno
            lines = text.splitlines()[start - 1:end]
            return start, end, numbered(lines, start)
    return None


def test_context(repo: str | Path, failure: Failure, header_lines: int = 30) -> str:
    out = []
    if failure.test_file:
        p = Path(repo) / failure.test_file
        if p.is_file():
            head = p.read_text(encoding="utf-8").splitlines()[:header_lines]
            out.append(f"### {failure.test_file} (imports, lines 1-{len(head)})\n{numbered(head, 1)}")
        found = find_test_source(repo, failure.test_file, failure.test_name)
        if found:
            s, e, src = found
            out.append(f"### {failure.test_file} :: {failure.test_name} (lines {s}-{e})\n{src}")
    return "\n\n".join(out)


def frame_context(repo: str | Path, failure: Failure, radius: int = 8, max_frames: int = 4) -> str:
    """Code around the traceback frames that live in the repo (skipping the test itself)."""
    out, seen = [], set()
    for path, line, func in reversed(failure.frames):
        rel = resolve_path(repo, path)
        if not rel or rel == failure.test_file or (rel, line) in seen:
            continue
        seen.add((rel, line))
        lines = (Path(repo) / rel).read_text(encoding="utf-8").splitlines()
        lo, hi = max(1, line - radius), min(len(lines), line + radius)
        out.append(f"### {rel}:{line} in {func or '?'}\n{numbered(lines[lo - 1:hi], lo)}")
        if len(out) >= max_frames:
            break
    return "\n\n".join(out)


DEF_RE = __import__("re").compile(r"^[ +\-]?\s*(?:async\s+)?def\s+(\w+)|^[ +\-]?\s*class\s+(\w+)", __import__("re").M)


def referenced_source(repo: str | Path, diff: str, max_chars: int = 6000) -> str:
    """Real source of the functions/classes a (failed) diff refers to, so the LLM can ground its
    next attempt instead of hallucinating code it never saw."""
    from .patcher import _parse_patch
    out, used = [], 0
    for path, _, hunks in _parse_patch(diff):
        p = Path(repo) / path
        if not p.is_file():
            out.append(f"### {path}: FILE DOES NOT EXIST")
            continue
        text = p.read_text(encoding="utf-8")
        names = {m.group(1) or m.group(2) for h in hunks for m in DEF_RE.finditer("\n".join(h))}
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
                start = min([d.lineno for d in node.decorator_list] + [node.lineno])
                src = "\n".join(lines[start - 1:min(node.end_lineno or start, start + 80)])
                if used + len(src) > max_chars:
                    break
                used += len(src)
                out.append(f"### {path} :: {node.name} (lines {start}-{node.end_lineno})\n{src}")
        if names and not any(path in o for o in out):
            out.append(f"### {path}: none of {sorted(names)} exist as functions in this file")
    return "\n\n".join(out)
