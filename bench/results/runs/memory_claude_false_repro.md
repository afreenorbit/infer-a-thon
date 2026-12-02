# ✅ Heisenhound report: `distributed/tests/test_scheduler.py::test_memory`

**Status:** `approved` — verified fix approved

## Evidence

| step | result |
|---|---|
| baseline (as-is) | 0/20 failed (263s) |
| with reproducer | 20/20 failed (240s) |
| signature vs CI | ✅ match (0.92) — signature similarity 0.92 matches (0.75) |
| fix **with** reproducer | 0/20 failed (583s) |
| fix without reproducer | 0/20 failed (581s) |

## Diagnosis (SIE)

**Likely cause:** `environment` (0.84), `test_order` (0.15), `resource_leak` (0.01)

**Facts extracted from the CI log:**

- *file path*: `/tests/test_scheduler.py`
- *error message*: `AssertionError`
- *timeout value*: `150 MiB`, `unmanaged_recent`, `170 MiB`

**Similar past flaky fixes in this repo:**

- `d0a93e950d` Fix flaky test_robust_to_bad_sizeof_estimates (#5753) (score 0.29)
- `0f6a4dfe6f` Fix flaky test_close_gracefully and test_lifetime (#5677) (score 0.15)
- `ef59142518` Fix flaky test_worker_metrics (#8154) (score 0.03)

**CI failure signature:**

```
test_memory :: AssertionError :: AssertionError: Expected 150 MiB <= unmanaged_recent <= 170 MiB; got: :: 
```

## Fix

The `150–170 MiB` check only holds while `leaking` is still running, because its 50 MiB heap counts as unmanaged until the task returns. The task ran for just 2s, so if the event loop was slow to reach the first poll (simulated by the 3.5s sleep), the result was already managed and the reading was about 100 MiB.

The fix makes the task run for 6s and raises `recent-to-old-time` to 10s, so it still covers the whole leak window. I scaled the timeouts that wait for memory to age from recent to old by the same amount. No asserts were changed or weakened.

```diff
diff --git a/distributed/tests/test_scheduler.py b/distributed/tests/test_scheduler.py
index b1bfd5be..e32d421a 100644
--- a/distributed/tests/test_scheduler.py
+++ b/distributed/tests/test_scheduler.py
@@ -3548,7 +3548,7 @@ async def assert_memory(
     client=True,
     Worker=Nanny,
     config={
-        "distributed.worker.memory.recent-to-old-time": "4s",
+        "distributed.worker.memory.recent-to-old-time": "10s",
         "distributed.worker.memory.spill": 0.7,
         "distributed.worker.memory.spill-compression": "zlib",
     },
@@ -3579,18 +3579,20 @@ async def test_memory(c, s, *nannies):
     # Wait for the memory readings to stabilize after workers go online
     await asyncio.sleep(2)
     await asyncio.gather(
-        assert_memory(a, "unmanaged_recent", 0, 5, timeout=10),
-        assert_memory(b, "unmanaged_recent", 0, 5, timeout=10),
-        assert_memory(s, "unmanaged_recent", 0, 10, timeout=10.1),
+        assert_memory(a, "unmanaged_recent", 0, 5, timeout=15),
+        assert_memory(b, "unmanaged_recent", 0, 5, timeout=15),
+        assert_memory(s, "unmanaged_recent", 0, 10, timeout=15.1),
     )
 
     print()
     print_memory_info("Starting memory")
 
     # 50 MiB heap + 100 MiB leak
-    # Note that runtime=2s is less than recent-to-old-time=4s
-    f1 = c.submit(leaking, 50, 100, 2, key="f1", workers=[a.name])
-    f2 = c.submit(leaking, 50, 100, 2, key="f2", workers=[b.name])
+    # Note that runtime=6s is less than recent-to-old-time=10s. The task must still
+    # be running (heap still unmanaged) when the assertion below polls, even if the
+    # event loop is sluggish.
+    f1 = c.submit(leaking, 50, 100, 6, key="f1", workers=[a.name])
+    f2 = c.submit(leaking, 50, 100, 6, key="f2", workers=[b.name])
 
     await asyncio.gather(
         assert_memory(a, "unmanaged_recent", 150, 170, timeout=1.8),
@@ -3653,12 +3655,12 @@ async def test_memory(c, s, *nannies):
 
     print_memory_info("After clearing spilled keys")
 
-    # Wait until 4s have passed since the spill to observe unmanaged_recent
+    # Wait until 10s have passed since the spill to observe unmanaged_recent
     # transition into unmanaged_old
     await asyncio.gather(
-        assert_memory(a, "unmanaged_recent", 0, 5, timeout=4.5),
-        assert_memory(b, "unmanaged_recent", 0, 5, timeout=4.5),
-        assert_memory(s, "unmanaged_recent", 0, 10, timeout=4.6),
+        assert_memory(a, "unmanaged_recent", 0, 5, timeout=10.5),
+        assert_memory(b, "unmanaged_recent", 0, 5, timeout=10.5),
+        assert_memory(s, "unmanaged_recent", 0, 10, timeout=10.6),
     )
 
     # When the leaked memory is cleared, unmanaged and unmanaged_old drop.
```

<details><summary>Reproducer used for verification (not committed)</summary>

```diff
diff --git a/distributed/tests/test_scheduler.py b/distributed/tests/test_scheduler.py
index b1bfd5be..3a053e54 100644
--- a/distributed/tests/test_scheduler.py
+++ b/distributed/tests/test_scheduler.py
@@ -3592,6 +3592,8 @@ async def test_memory(c, s, *nannies):
     f1 = c.submit(leaking, 50, 100, 2, key="f1", workers=[a.name])
     f2 = c.submit(leaking, 50, 100, 2, key="f2", workers=[b.name])
 
+    # Simulate a slow CI event loop: the first poll happens only after the 2s task has finished  # heisenhound-repro
+    await asyncio.sleep(3.5)  # heisenhound-repro
     await asyncio.gather(
         assert_memory(a, "unmanaged_recent", 150, 170, timeout=1.8),
         assert_memory(b, "unmanaged_recent", 150, 170, timeout=1.8),
```
</details>

## Attempts

| stage | # | outcome | detail |
|---|---|---|---|
| repro | 1 | accepted |  |
| fix | 1 | accepted |  |

## Cost

- LLM calls: 2, tokens: 24,489, cost: $0.20
- SIE calls: 4
- wall clock: 1760s
- SIE used: yes

_Generated by Heisenhound — nothing was pushed or opened automatically._