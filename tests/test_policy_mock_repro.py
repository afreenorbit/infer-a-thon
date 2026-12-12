"""A fix may not mock a function the reproducer calls: that silences the reproducer instead of fixing the cause.

Seen in a real run on tox-dev/filelock (pre-cf092c7): the reproducer forced slowness with `time.sleep(0.15)`, and
Claude's first "fix" stubbed `time.sleep` for the whole test, so the forced slowness disappeared and the timing
assertion passed while a slow machine would still fail it.
"""
from heisenhound.policy import check_neutralizes_repro

REPRO = """\
--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,3 +1,4 @@
     started = time.perf_counter()
+    time.sleep(0.15)  # heisenhound-repro
     assert lock.claims == ()
"""

STUB_SLEEP = """\
--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,2 +1,4 @@
     os.utime(private_path, (0, 0))
+    sleep = mocker.patch.object(time, "sleep")
+    sleep.side_effect = lambda _seconds: None
"""

MAINTAINERS = """\
--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,4 +1,4 @@
-    started = time.perf_counter()
+    sleep = mocker.patch("filelock._strict.time.sleep")
     assert lock.claims == ()
-    assert (n, elapsed < 0.1) == (1, True)
+    assert (n, sleep.call_count) == (1, 0)
"""

HONEST = """\
--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -1,3 +1,3 @@
-    assert (n, elapsed < 0.1) == (1, True)
+    assert (n, unlink.call_count) == (1, 1)
"""


def test_fix_that_mocks_the_reproducers_call_is_refused():
    assert check_neutralizes_repro(STUB_SLEEP, REPRO) == ["mocks sleep()"]


def test_mocking_the_same_function_where_the_library_uses_it_is_also_refused():
    # Conservative: the reproducer's `time.sleep` and the library's `filelock._strict.time.sleep` are the same
    # function, so the rule cannot tell them apart from the diff. Better one extra attempt than a silenced repro.
    assert check_neutralizes_repro(MAINTAINERS, REPRO) == ["mocks sleep()"]


def test_fix_without_mocks_is_fine():
    assert check_neutralizes_repro(HONEST, REPRO) == []
