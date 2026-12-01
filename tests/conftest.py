import shutil
import sys
from pathlib import Path

import pytest

from heisenhound.gitutil import git

TOY = Path(__file__).parent / "toy_repo"


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message, identity=True)
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return repo


@pytest.fixture
def toy_repo(tmp_path):
    """A copy of tests/toy_repo in a fresh git repo (on main, one commit)."""
    repo = tmp_path / "toy"
    shutil.copytree(TOY, repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    git(repo, "init", "-q", "-b", "main")
    commit_all(repo, "initial toy repo")
    return repo


@pytest.fixture
def python_exe():
    return sys.executable
