"""Early stopping and parallel runs (docs/SPEED.md): verdicts must not change, only time."""
from __future__ import annotations

import importlib.util
import sys
import time
from itertools import product

import pytest
import toy_patches as P

from heisenhound import langs
from heisenhound.agent import FlakeAgent
from heisenhound.llm import ScriptedLLM
from heisenhound.policy import ActionLog
from heisenhound.runner import PytestRunner, StopRule
from heisenhound.sie_layer import FakeSIE

# A plausible-looking fix that does not fix anything: with the reproducer the job takes 200 ms, so it still fails.
WRONG_FIX = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -16,4 +16,4 @@ def test_flaky():
     os.environ["TOY_DELAY"] = "1"  # heisenhound-repro: force the slow job path
     job = run_job()
-    time.sleep(0.05)  # assumes the job is done within 50ms
+    time.sleep(0.1)  # give the job a bit more time
     assert job.done, "job not finished in time"
'''


# ------------------------------------------------------------------ stop rules
@pytest.mark.parametrize("count,threshold,max_pass", [(20, 0.9, 2), (30, 0.9, 3), (10, 0.9, 1), (6, 0.9, 0),
                                                      (5, 1.0, 0)])
def test_reproducer_rule_limits(count, threshold, max_pass):
    assert StopRule.for_reproducer(count, threshold).max_pass == max_pass


@pytest.mark.parametrize("count", range(1, 31))
def test_reproducer_rule_never_stops_a_batch_that_could_still_pass(count):
    """If the rule fires after `p` passes, no way of finishing the batch reaches the threshold."""
    rule = StopRule.for_reproducer(count, 0.9)
    for passes, fails in product(range(count + 1), repeat=2):
        if passes + fails > count or not rule.hit(passes, fails):
            continue
        best = (count - passes) / count  # every remaining run fails
        assert best < 0.9, (count, passes, fails)
    # and it fires exactly when the threshold became unreachable
    for passes in range(count + 1):
        assert rule.hit(passes, 0) == ((count - passes) / count < 0.9 - 1e-9), (count, passes)


def test_fix_rule_stops_at_first_failure():
    rule = StopRule.for_fix()
    assert not rule.hit(passed=29, bad=0) and rule.hit(passed=0, bad=1)


# ------------------------------------------------------------------ RepeatRunner (one process per run)
FLAKY_CMD_PY = (
    "import os, sys, time\n"
    "p = os.environ['HH_COUNTER']\n"
    "try:\n"
    "    n = int(open(p).read()) + 1\n"
    "except Exception:\n"
    "    n = 1\n"
    "try:\n"
    "    open(p, 'w').write(str(n))\n"
    "except Exception:\n"
    "    pass\n"
    "time.sleep(float(os.environ.get('HH_SLEEP', '0')))\n"
    "fail = os.environ.get('HH_MODE') == 'fail'\n"
    "print('[   1 tests successful ]' if not fail else '[   0 tests successful ]')\n"
    "print('[   0 tests failed ]' if not fail else '[   1 tests failed ]')\n"
    "sys.exit(1 if fail else 0)\n"
)


def _runner(tmp_path, mode: str, workers: int = 1, sleep: float = 0.0) -> langs.RepeatRunner:
    script = tmp_path / "fake_test.py"
    script.write_text(FLAKY_CMD_PY, encoding="utf-8")
    cmd = f"& '{sys.executable}' '{script}'" if sys.platform == "win32" else f"'{sys.executable}' '{script}'"
    return langs.RepeatRunner(tmp_path, cmd, langs.get("java"), timeout_s=60, workers=workers,
                              env={"HH_COUNTER": str(tmp_path / "n"), "HH_MODE": mode, "HH_SLEEP": str(sleep)})


@pytest.mark.slow
@pytest.mark.parametrize("workers", [1, 3])
def test_repeat_runner_stops_a_failing_fix_early(tmp_path, workers):
    stats = _runner(tmp_path, "fail", workers).run("x::t", 12, stop=StopRule.for_fix())
    assert stats.stopped_early and stats.planned == 12 and stats.failed >= 1
    assert stats.count < 12 and stats.count <= workers  # only the runs already started when it failed
    if workers == 1:
        assert int((tmp_path / "n").read_text()) == stats.count  # later runs never started


@pytest.mark.slow
@pytest.mark.parametrize("workers", [1, 4])
def test_repeat_runner_passing_batch_runs_everything(tmp_path, workers):
    stats = _runner(tmp_path, "pass", workers).run("x::t", 8, stop=StopRule.for_fix())
    assert not stats.stopped_early and stats.count == 8 and stats.passed == 8 and stats.workers == workers


@pytest.mark.slow
def test_repeat_runner_parallel_is_faster(tmp_path):
    (tmp_path / "a").mkdir()
    t = time.perf_counter()
    _runner(tmp_path / "a", "pass", 1, sleep=0.6).run("x::t", 6)
    serial = time.perf_counter() - t
    (tmp_path / "b").mkdir()
    t = time.perf_counter()
    stats = _runner(tmp_path / "b", "pass", 3, sleep=0.6).run("x::t", 6)
    parallel = time.perf_counter() - t
    assert stats.passed == 6
    assert parallel < serial * 0.75, (serial, parallel)


# ------------------------------------------------------------------ pytest runner
@pytest.mark.slow
def test_pytest_runner_maxfail_stops_early(toy_repo, python_exe):
    r = PytestRunner(toy_repo, python_exe, env={"TOY_DELAY": "1"})
    stats = r.run("test_toy.py::test_flaky", 10, stop=StopRule.for_fix())
    assert stats.stopped_early and stats.count == 1 and stats.failed == 1 and stats.planned == 10


@pytest.mark.slow
@pytest.mark.skipif(importlib.util.find_spec("xdist") is None, reason="pytest-xdist not installed")
def test_pytest_runner_xdist_counts_match(toy_repo, python_exe):
    stats = PytestRunner(toy_repo, python_exe, workers=2).run("test_toy.py::test_always_passes", 8)
    assert stats.passed == 8 and stats.count == 8 and stats.workers == 2
    forced = PytestRunner(toy_repo, python_exe, env={"TOY_DELAY": "1"}, workers=2).run("test_toy.py::test_flaky", 6)
    assert forced.failed == 6 and forced.failures


# ------------------------------------------------------------------ agent
def _agent(repo, python_exe, answers, tmp_path, **kw):
    llm = ScriptedLLM([f"```diff\n{a}```\nExplanation." for a in answers])
    return FlakeAgent(repo, FakeSIE(), llm, PytestRunner(repo, python_exe), runs=10,
                      action_log=ActionLog(tmp_path / "actions.jsonl"), **kw)


@pytest.mark.slow
@pytest.mark.parametrize("early", [True, False])
def test_agent_same_verdict_with_and_without_early_stop(toy_repo, python_exe, tmp_path, early):
    r = _agent(toy_repo, python_exe, [P.WEAK_REPRO, P.REPRO, WRONG_FIX, P.FIX], tmp_path, early_stop=early).run(P.CI_LOG)
    assert r.status == "approved", r.message
    assert [a.outcome for a in r.attempts] == ["not_failing", "accepted", "still_failing", "accepted"]
    wrong_fix = r.attempts[2].stats[0]
    assert wrong_fix["stopped_early"] is early
    assert wrong_fix["count"] == (1 if early else 10) and wrong_fix["failed"] >= 1
    # accepted stages always ran every planned run
    assert r.repro["count"] == 10 and r.fix_with_repro["count"] == 10 and r.fix_without_repro["count"] == 10
