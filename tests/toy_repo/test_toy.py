import time

from toy.jobs import run_job


def test_always_passes():
    assert 1 + 1 == 2


def test_always_fails():
    raise ValueError("this is a real bug, not a flake")


def test_flaky():
    job = run_job()
    time.sleep(0.05)  # assumes the job is done within 50ms
    assert job.done, "job not finished in time"
