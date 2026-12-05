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


def test_fuzzy_apply_strips_copied_line_number_gutter(toy_repo):
    diff = """--- a/test_toy.py
+++ b/test_toy.py
@@
   15 | def test_flaky():
+   15.1|     job = None  # heisenhound-repro
   16 |     job = run_job()
"""
    patcher.apply(toy_repo, diff)
    assert "    job = None  # heisenhound-repro\n    job = run_job()" in (toy_repo / "test_toy.py").read_text()


def test_referenced_source_grounds_failed_hunks(toy_repo):
    from heisenhound.codectx import referenced_source
    diff = "--- a/toy/jobs.py\n+++ b/toy/jobs.py\n@@\n def run_job(hallucinated):\n-    return 1\n+    return 2\n"
    src = referenced_source(toy_repo, diff)
    assert "def run_job() -> Job:" in src and "TOY_DELAY" in src
    assert "FILE DOES NOT EXIST" in referenced_source(toy_repo, diff.replace("toy/jobs.py", "nope.py"))


def test_work_branch_never_reuses_an_existing_branch(toy_repo):
    git(toy_repo, "branch", "heisenhound/test_flaky")
    name = patcher.ensure_work_branch(toy_repo, "heisenhound/test_flaky")
    assert name == "heisenhound/test_flaky-2" == current_branch(toy_repo)


def test_same_message_from_a_different_assert_is_not_the_same_failure():
    """Found on dask/distributed#9053: CI failed on `assert len(code) == 1`, the local reproducer on
    `assert len(computations) == 1` - both print `assert 2 == 1`."""
    ci = parse_log("____ test_x ____\n\n>       assert len(code) == 1\nE       assert 2 == 1\n\nt.py:9: AssertionError\n")[0]
    local = parse_log("____ test_x ____\nt.py:5: in fetch\n    assert len(computations) == 1\nE   assert 2 == 1\n")[0]
    assert ci.failing_line == "assert len(code) == 1"
    assert local.failing_line == "assert len(computations) == 1"
    m = compare(ci, local, FakeSIE())
    assert not m.same and "different failing line" in m.reason
    same = parse_log("____ test_x ____\nt.py:7: in test_x\n    assert len(code) == 1\nE   assert 2 == 1\n")[0]
    assert compare(ci, same, FakeSIE()).same


def test_failure_raised_by_reproducer_code_never_matches():
    """Seen with Claude on dask/distributed#9053: the reproducer inserted a copy of CI's failing assert."""
    ci = parse_log("____ test_x ____\n\n>       assert len(code) == 1\nE       assert 2 == 1\n\nt.py:9: AssertionError\n")[0]
    local = parse_log("____ test_x ____\nt.py:5: in test_x\n    assert len(code) == 1  # heisenhound-repro\nE   assert 2 == 1\n")[0]
    m = compare(ci, local, FakeSIE())
    assert not m.same and "reproducer's own code" in m.reason


TIMEOUT_TMPL = """____ test_x ____

>                   raise asyncio.TimeoutError(
E                   asyncio.exceptions.TimeoutError: Test timeout after 30s.
E                   ========== Test stack trace starts here ==========
E                   Stack for <Task pending name='Task-1' coro=<test_x() running at /r/t.py:9>> (most recent call last):
E                     File "/r/t.py", line {line}, in test_x
E                       {code}

distributed/utils_test.py:1018: TimeoutError
"""


def test_timeouts_compare_where_the_test_was_stuck_not_the_shared_raise_line():
    """dask/distributed#6999: every gen_cluster timeout raises from the same helper line; the useful
    signal is the line the suspended test coroutine was waiting on."""
    ci = parse_log(TIMEOUT_TMPL.format(line=1105, code="await asyncio.sleep(0.01)"))[0]
    assert ci.failing_line == "await asyncio.sleep(0.01)"
    moved = parse_log(TIMEOUT_TMPL.format(line=1182, code="await asyncio.sleep(0.01)"))[0]
    assert compare(ci, moved, FakeSIE()).same  # line numbers drift between CI and local checkout
    elsewhere = parse_log(TIMEOUT_TMPL.format(line=1190, code="await c.gather(futs1)"))[0]
    assert "different failing line" in compare(ci, elsewhere, FakeSIE()).reason
    repro = parse_log(TIMEOUT_TMPL.format(line=1180, code="await asyncio.sleep(60)  # heisenhound-repro"))[0]
    assert "reproducer's own code" in compare(ci, repro, FakeSIE()).reason


MEM_TMPL = ("FAILED distributed/tests/test_scheduler.py::test_memory - AssertionError: Expected 150 MiB <= "
            "unmanaged_recent <= 170 MiB; got:\nProcess memory (RSS)  : 323.94 MiB\n"
            "  - unmanaged (recent): {v}\nSpilled to disk       : 0 B\n")


def test_value_off_on_the_other_side_is_a_different_failure():
    """dask/distributed#9404: CI read 171.70 MiB (> 170, noise); a reproducer read 0 B (< 150,
    a timing bug). Same message, opposite side - not the same failure."""
    from heisenhound.signature import off_side
    ci = parse_log(MEM_TMPL.format(v="171.70 MiB"))[0]
    assert off_side(ci) == "above"
    low = parse_log(MEM_TMPL.format(v="0 B"))[0]
    assert off_side(low) == "below"
    m = compare(ci, low, FakeSIE())
    assert not m.same and "other side" in m.reason
    assert "other side" not in compare(ci, parse_log(MEM_TMPL.format(v="190 MiB"))[0], FakeSIE()).reason
    eq = lambda a, b: parse_log(f"____ test_x ____\nt.py:7: in test_x\n    assert len(d) == 10\nE   assert {a} == {b}\n")[0]
    assert off_side(eq(9, 10)) == "below" and off_side(eq(11, 10)) == "above"
    assert "other side" in compare(eq(9, 10), eq(11, 10), FakeSIE()).reason


def test_range_message_about_a_different_quantity_is_a_different_failure():
    """Groq's accepted `test_memory` reproducer failed `Expected 0 MiB <= spilled <= 0 MiB` (129 B spilled), a
    different bound than CI's `unmanaged_recent`; it passed every earlier check (same exception, same raise
    line, similarity 0.98)."""
    from heisenhound.signature import range_name
    ci = parse_log(MEM_TMPL.format(v="171.70 MiB"))[0]
    other = parse_log(MEM_TMPL.format(v="171.70 MiB").replace("unmanaged_recent", "spilled"))[0]
    assert range_name(ci) == "unmanagedrecent" and range_name(other) == "spilled"
    m = compare(ci, other, FakeSIE())
    assert not m.same and "different quantity" in m.reason
    assert "different quantity" not in compare(ci, ci, FakeSIE()).reason

def test_reproducer_must_match_ci_in_most_failures_not_just_one():
    """Groq's accepted `test_memory` reproducer failed 20/20 but its failures were a mix of CI's bound
    (`unmanaged_recent`) and another (`spilled`): matching any one failure is not enough."""
    from heisenhound.signature import best_match
    ci = parse_log(MEM_TMPL.format(v="171.70 MiB"))[0]
    good = parse_log(MEM_TMPL.format(v="186 MiB"))[0]
    other = parse_log(MEM_TMPL.format(v="186 MiB").replace("unmanaged_recent", "spilled"))[0]
    assert best_match(ci, [good, good, good], FakeSIE()).same
    mixed = best_match(ci, [good, other], FakeSIE())
    assert not mixed.same and "1/2 local failures match" in mixed.reason and mixed.fraction == 0.5
    assert best_match(ci, [good, good, other], FakeSIE()).same  # 2 of 3 is enough