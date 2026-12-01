from conftest import commit_all

from heisenhound.history import FixIndex, mine_fixes
from heisenhound.sie_layer import FakeSIE


def make_history(repo):
    shas = {}
    (repo / "a.py").write_text("def test_a():\n    wait(timeout=1)\n")
    shas["a"] = commit_all(repo, "Fix flaky test_a timeout (#1)")
    (repo / "b.py").write_text("def test_b():\n    listen(port=free_port())  # port in use\n")
    shas["b"] = commit_all(repo, "Fix flaky test_b port already in use (#2)")
    (repo / "c.py").write_text("x = 1\n")
    shas["c"] = commit_all(repo, "Unrelated refactor")
    (repo / "d.py").write_text("y = 1\n")
    shas["d"] = commit_all(repo, "Run flake8 on everything")
    (repo / "e.py").write_text("lock = Lock()\n")
    shas["e"] = commit_all(repo, "Deflake test_e race on shared state\n\nCloses (#5)")
    return shas


def test_mine_finds_only_flaky_fixes(git_repo):
    shas = make_history(git_repo)
    fixes = mine_fixes(git_repo)
    assert [f.sha for f in fixes] == [shas["e"], shas["b"], shas["a"]]  # newest first, no flake8
    assert [f.pr for f in fixes] == [5, 2, 1]
    assert fixes[1].files == ["b.py"]
    assert "+def test_b" in fixes[1].diff


def test_before_excludes_later_commits(git_repo):
    shas = make_history(git_repo)
    fixes = mine_fixes(git_repo, before=shas["b"])
    assert [f.sha for f in fixes] == [shas["b"], shas["a"]]
    fixes = mine_fixes(git_repo, before=f"{shas['b']}~1")
    assert [f.sha for f in fixes] == [shas["a"]]


def test_search_returns_port_fix_first(git_repo):
    make_history(git_repo)
    sie = FakeSIE()
    index = FixIndex.build(mine_fixes(git_repo), sie)
    hits = index.search("OSError: Address already in use, port 8787", sie, k=2)
    assert "port" in hits[0].fix.subject
    assert len(hits) == 2 and hits[0].rerank is not None


def test_search_respects_allowed_and_exclude(git_repo):
    shas = make_history(git_repo)
    sie = FakeSIE()
    index = FixIndex.build(mine_fixes(git_repo), sie)
    hits = index.search("port already in use", sie, k=3, allowed={shas["a"], shas["e"]})
    assert {h.fix.sha for h in hits} == {shas["a"], shas["e"]}
    hits = index.search("port already in use", sie, k=3, exclude=[shas["b"]])
    assert shas["b"] not in {h.fix.sha for h in hits}


def test_save_load_roundtrip(git_repo, tmp_path):
    make_history(git_repo)
    index = FixIndex.build(mine_fixes(git_repo), FakeSIE())
    index.save(tmp_path / "idx")
    loaded = FixIndex.load(tmp_path / "idx")
    assert loaded.fixes == index.fixes
    assert (loaded.vectors == index.vectors).all()


def test_search_with_mismatched_embedding_model_raises_clearly(git_repo):
    import numpy as np
    import pytest
    from heisenhound.history import IndexMismatchError
    make_history(git_repo)
    index = FixIndex.build(mine_fixes(git_repo), FakeSIE())
    index.vectors = np.zeros((len(index), 384), dtype=np.float32)  # as if built by another model
    with pytest.raises(IndexMismatchError, match="rebuild"):
        index.search("port", FakeSIE())
