"""Repo hygiene guards that need a git checkout (skipped otherwise)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


@pytest.fixture(scope="module")
def eol_rows():
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    rows = []
    for line in _git("ls-files", "--eol", "--", "bench/logs", "tests/fixtures").splitlines():
        parts = line.split(None, 3)  # i/<eol> w/<eol> attr/<...> <path>
        if len(parts) == 4:
            rows.append((parts[0], parts[2], parts[3].strip()))
    if not rows:
        pytest.skip("no tracked logs/fixtures")
    return rows


def test_lf_attributed_logs_are_stored_with_lf(eol_rows):
    """`.gitattributes` says `*.log text eol=lf`. A log committed with CRLF or mixed endings shows as modified
    on every checkout and pull until it is renormalised, so keep the index LF-only."""
    bad = [(path, idx) for idx, attr, path in eol_rows
           if path.endswith(".log") and "eol=lf" in attr and idx in ("i/crlf", "i/mixed")]
    assert bad == [], f"run `git add --renormalize -- {' '.join(p for p, _ in bad)}`: {bad}"
