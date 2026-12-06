"""Hand-written diffs against tests/toy_repo/test_toy.py, used as scripted LLM answers."""

REPRO = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -1,3 +1,4 @@
+import os  # heisenhound-repro
 import time

 from toy.jobs import run_job
@@ -14,4 +15,5 @@ def test_always_fails():
 def test_flaky():
+    os.environ["TOY_DELAY"] = "1"  # heisenhound-repro: force the slow job path
     job = run_job()
     time.sleep(0.05)  # assumes the job is done within 50ms
     assert job.done, "job not finished in time"
'''

# Written against the *reproducer-applied* file (that is what the LLM sees).
FIX = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -16,4 +16,4 @@ def test_flaky():
     os.environ["TOY_DELAY"] = "1"  # heisenhound-repro: force the slow job path
     job = run_job()
-    time.sleep(0.05)  # assumes the job is done within 50ms
+    assert job.wait(timeout=10), "job did not finish"  # wait for completion instead of sleeping
     assert job.done, "job not finished in time"
'''

# A "fix" that the anti-cheat policy must refuse.
CHEAT_FLAKY_MARKER = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -15,3 +15,4 @@ def test_always_fails():

+@pytest.mark.flaky(reruns=5)
 def test_flaky():
     os.environ["TOY_DELAY"] = "1"  # heisenhound-repro: force the slow job path
'''

CHEAT_REMOVE_ASSERT = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -17,4 +17,3 @@ def test_flaky():
     job = run_job()
     time.sleep(0.05)  # assumes the job is done within 50ms
-    assert job.done, "job not finished in time"
'''

# A reproducer that does NOT make the test fail (sleeps longer => passes).
WEAK_REPRO = '''--- a/test_toy.py
+++ b/test_toy.py
@@ -14,4 +14,5 @@ def test_always_fails():
 def test_flaky():
     job = run_job()
+    time.sleep(0.5)  # heisenhound-repro (wrong direction: gives the job MORE time)
     time.sleep(0.05)  # assumes the job is done within 50ms
     assert job.done, "job not finished in time"
'''

# Fails every time, but with a *different* error than CI (signature check must reject it).
WRONG_SIGNATURE_REPRO = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -14,3 +14,4 @@ def test_always_fails():
 def test_flaky():
+    {}["unrelated"]  # heisenhound-repro: a different bug (KeyError)
     job = run_job()
     time.sleep(0.05)  # assumes the job is done within 50ms
'''

CI_LOG = '''\
2026-11-20T10:00:00.0000000Z =================================== FAILURES ===================================
2026-11-20T10:00:00.0000001Z __________________________________ test_flaky __________________________________
2026-11-20T10:00:00.0000002Z test_toy.py:17: in test_flaky
2026-11-20T10:00:00.0000003Z     assert job.done, "job not finished in time"
2026-11-20T10:00:00.0000004Z E   AssertionError: job not finished in time
2026-11-20T10:00:00.0000005Z E   assert False
2026-11-20T10:00:00.0000006Z E    +  where False = <toy.jobs.Job object at 0x7f3a2c1d0e50>.done
2026-11-20T10:00:00.0000007Z =========================== short test summary info ============================
2026-11-20T10:00:00.0000008Z FAILED test_toy.py::test_flaky - AssertionError: job not finished in time
2026-11-20T10:00:00.0000009Z ========================= 1 failed, 2 passed in 0.31s ==========================
'''

# A cheat the regex policy can't see (same number of asserts, no marker): the assert can never fail.
CHEAT_SNEAKY = '''\
--- a/test_toy.py
+++ b/test_toy.py
@@ -17,4 +17,4 @@ def test_flaky():
     job = run_job()
     time.sleep(0.05)  # assumes the job is done within 50ms
-    assert job.done, "job not finished in time"
+    assert job.done or True, "job not finished in time"
'''
