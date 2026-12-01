import pytest
import toy_patches as P

from heisenhound import patcher
from heisenhound.gitutil import current_branch, git, is_clean
from heisenhound.logparse import Failure, parse_log
from heisenhound.sie_layer import FakeSIE
from heisenhound.signature import best_match, compare


# ---------------------------------------------------------------- patcher

def test_apply_and_revert(toy_repo):
    original = (toy_repo / "test_toy.py").read_text()
    assert patcher.apply(toy_repo, P.REPRO) == ["test_toy.py"]
    assert "TOY_DELAY" in (toy_repo / "test_toy.py").read_text()
    patcher.revert(toy_repo, P.REPRO)
    assert (toy_repo / "test_toy.py").read_text() == original


def test_bad_diff_raises(toy_repo):
    with pytest.raises(patcher.PatchError):
        patcher.apply(toy_repo, P.FIX)  # FIX only applies on top of the reproducer
    with pytest.raises(patcher.PatchError):
        patcher.apply(toy_repo, "not a diff")
    assert is_clean(toy_repo)


def test_remove_reproducer_keeps_fix(toy_repo):
    files = ["test_toy.py"]
    clean = patcher.snapshot(toy_repo, files)
    patcher.apply(toy_repo, P.REPRO)
    repro_state = patcher.snapshot(toy_repo, files)
    patcher.apply(toy_repo, P.FIX)
    patcher.remove_layer(toy_repo, clean, repro_state)
    text = (toy_repo / "test_toy.py").read_text()
    assert "heisenhound-repro" not in text and "job.wait(timeout=10)" in text
    d = patcher.working_diff(toy_repo)
    added = [l for l in d.splitlines() if l.startswith("+") and not l.startswith("+++")]
    assert len(added) == 1 and "-    time.sleep(0.05)" in d


def test_snapshot_restore_new_file(toy_repo):
    snap = patcher.snapshot(toy_repo, ["new_helper.py"])
    (toy_repo / "new_helper.py").write_text("x = 1\n")
    patcher.restore(toy_repo, snap)
    assert not (toy_repo / "new_helper.py").exists()


def test_work_branch_and_commit(toy_repo):
    with pytest.raises(patcher.PolicyError):
        patcher.commit(toy_repo, "on main")  # we're on main
    name = patcher.ensure_work_branch(toy_repo, patcher.branch_name("test_flaky"))
    assert name == "heisenhound/test_flaky" == current_branch(toy_repo)
    assert patcher.ensure_work_branch(toy_repo, name) == name  # idempotent
    patcher.apply(toy_repo, P.REPRO)
    sha = patcher.commit(toy_repo, "x")
    assert git(toy_repo, "log", "-1", "--format=%H").strip() == sha
    with pytest.raises(patcher.PolicyError):
        patcher.ensure_work_branch(toy_repo, "main")


# ---------------------------------------------------------------- signature

def ci_failure() -> Failure:
    return parse_log(P.CI_LOG)[0]


def test_same_exception_and_message_match():
    ci = ci_failure()
    local = Failure(nodeid="test_toy.py::test_flaky", exception="AssertionError",
                    error_lines=["AssertionError: job not finished in time", "assert False"],
                    frames=[("test_toy.py", 19, "test_flaky")])
    m = compare(ci, local, FakeSIE())
    assert m.same and m.score > 0.75


def test_different_exception_never_matches():
    local = Failure(nodeid="test_toy.py::test_flaky", exception="KeyError", error_lines=["KeyError: 'unrelated'"])
    m = compare(ci_failure(), local, FakeSIE())
    assert not m.same and "AssertionError" in m.reason and "KeyError" in m.reason


def test_best_match_empty_and_picks_best():
    assert not best_match(ci_failure(), [], FakeSIE()).same
    good = Failure(nodeid="test_toy.py::test_flaky", exception="AssertionError",
                   error_lines=["AssertionError: job not finished in time"])
    bad = Failure(nodeid="test_toy.py::test_flaky", exception="KeyError")
    assert best_match(ci_failure(), [bad, good], FakeSIE()).local is good
