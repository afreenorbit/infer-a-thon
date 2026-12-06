"""Repo hygiene guards that need a git checkout (skipped otherwise)."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


def parse_eol_line(line: str) -> tuple[str, str, str] | None:
    """(index eol, attributes, path) from one `git ls-files --eol` line, e.g.
    `i/lf    w/lf    attr/text eol=lf      \tbench/logs/x.log`. The path follows a TAB; the attribute field
    itself can contain spaces (`attr/text eol=lf`), so it must not be split on whitespace."""
    if "\t" not in line:
        return None
    meta, path = line.split("\t", 1)
    fields = meta.split()
    if len(fields) < 3:
        return None
    return fields[0], " ".join(fields[2:]), path.strip()


def test_parse_eol_line_keeps_multiword_attributes():
    assert parse_eol_line("i/mixed w/-text attr/text eol=lf      \tbench/logs/a b.log") == \
        ("i/mixed", "attr/text eol=lf", "bench/logs/a b.log")
    assert parse_eol_line("i/lf    w/lf    attr/text=auto eol=lf \tREADME.md") == ("i/lf", "attr/text=auto eol=lf", "README.md")
    assert parse_eol_line("no tab here") is None


@pytest.fixture(scope="module")
def eol_rows():
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    rows = [r for r in map(parse_eol_line, _git("ls-files", "--eol").splitlines()) if r]
    if not rows:
        pytest.skip("no tracked files")
    return rows


def test_lf_attributed_files_are_stored_with_lf(eol_rows):
    """`.gitattributes` asks for LF (`* text=auto eol=lf`, `*.log text eol=lf`). A file committed with CRLF or
    mixed endings shows as modified on every checkout and pull until it is renormalised, so keep the index LF."""
    bad = [(path, idx) for idx, attr, path in eol_rows if "eol=lf" in attr and idx in ("i/crlf", "i/mixed")]
    # `git add --renormalize` fixes CRLF but only partly cleans CR-CR-LF; strip the CR bytes, then `git add`.
    assert bad == [], f"store these with LF line endings, then `git add` them: {bad}"
