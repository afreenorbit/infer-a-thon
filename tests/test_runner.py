import pytest

from heisenhound.runner import PytestRunner, RunStats, build_command, calibrate_count, run_repeated

pytestmark = pytest.mark.slow


def test_always_fails(toy_repo, python_exe):
    s = run_repeated(toy_repo, "test_toy.py::test_always_fails", 5, python_exe)
    assert (s.failed, s.passed) == (5, 0)
    assert s.fail_rate == 1.0
    assert s.failures and s.failures[0].exception == "ValueError"
    assert s.failures[0].nodeid == "test_toy.py::test_always_fails"
    assert s.short().startswith("5/5 failed")


def test_always_passes(toy_repo, python_exe):
    s = run_repeated(toy_repo, "test_toy.py::test_always_passes", 5, python_exe)
    assert (s.failed, s.passed, s.fail_rate) == (0, 5, 0.0)
    assert s.failures == []


def test_flaky_is_flaky_and_forced_by_env(toy_repo, python_exe):
    natural = run_repeated(toy_repo, "test_toy.py::test_flaky", 20, python_exe)
    assert 0 < natural.failed < 20
    assert natural.failures[0].exception == "AssertionError"
    forced = PytestRunner(toy_repo, python_exe, env={"TOY_DELAY": "1"}).run("test_toy.py::test_flaky", 5)
    assert forced.failed == 5


def test_build_command_and_calibrate():
    cmd = build_command("py", "a.py::t", 7, ["--runslow"])
    assert cmd[:4] == ["py", "-m", "pytest", "a.py::t"] and "--count=7" in cmd and cmd[-1] == "--runslow"
    assert calibrate_count(4.0, budget_s=300) == 75
    assert calibrate_count(60.0, budget_s=300) == 30
    assert calibrate_count(0.01, budget_s=300) == 200


def test_runstats_dict():
    s = RunStats("x", 10, passed=7, failed=3)
    assert s.to_dict()["fail_rate"] == 0.3


def test_timeout_kills_the_whole_process_tree(tmp_path, python_exe):
    import shutil, time
    from pathlib import Path
    repo = tmp_path / "hang"
    shutil.copytree(Path(__file__).parent / "toy_repo_hang", repo)
    t = time.perf_counter()
    s = run_repeated(repo, "test_hang.py::test_spawns_child_and_hangs", 1, python_exe, timeout_s=5)
    assert s.timed_out and s.bad == 1
    assert time.perf_counter() - t < 60  # did not wait for the 120s child


def test_reruns_count_as_hidden_failures():
    from heisenhound.logparse import summarize_counts
    assert summarize_counts("2 failed, 27 passed, 5 rerun in 9.1s")["rerun"] == 5
    s = RunStats("x", 30, passed=28, failed=2, reruns=5)
    assert s.bad == 7 and s.attempts == 35 and s.ran == 30
    assert "hidden by reruns" in s.short()
