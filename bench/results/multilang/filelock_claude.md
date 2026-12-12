# 🛠️ Heisenhound report: `tests/test_strict_soft_failures.py::test_strict_soft_reaper_does_not_retry_sharing_error`

**Status:** `no_fix` — no fix survived verification

## Evidence

| step | result |
|---|---|
| baseline (as-is) | 0/30 failed (5s) |
| with reproducer | 30/30 failed (10s) |
| signature vs CI | ✅ match (0.99) — signature similarity 0.99 matches (0.75) |
| fix **with** reproducer | — |
| fix without reproducer | — |

## Diagnosis (SIE)

**Likely cause:** `test_order` (0.82), `nondeterminism` (0.07), `concurrency` (0.05)

**Facts extracted from the CI log:**

- *file path*: `tmp_path`
- *function name*: `_private_claim_path`, `StrictSoftFileLock`
- *error message*: `sharing violation`, `AssertionError`
- *timeout value*: `elapsed`

**Similar past flaky fixes in this repo:**

- `bb16d39662` 🧪 test: deflake six scheduled-run failures (#704) (score 0.01)
- `6689d82172` 🧪 test(strict): deflake close-fault injections on graalpy (#697) (score 0.00)
- `dfb8cc78d3` Re-raise error if cannot create file for some reason for soft locks (score 0.00)

**CI failure signature:**

```
test_strict_soft_reaper_does_not_retry_sharing_error :: AssertionError :: assert (1, False, True) == (1, True, True) | At index 1 diff: False != True | Full diff: (-: missing in left side, +: extra in left side) :: test_strict_soft_failures.py
```

<details><summary>Reproducer used for verification (not committed)</summary>

```diff
diff --git a/tests/test_strict_soft_failures.py b/tests/test_strict_soft_failures.py
index be123ea..384a86f 100644
--- a/tests/test_strict_soft_failures.py
+++ b/tests/test_strict_soft_failures.py
@@ -497,6 +497,7 @@ def test_strict_soft_reaper_does_not_retry_sharing_error(tmp_path: Path, mocker:
     )
 
     started = time.perf_counter()
+    time.sleep(0.15)  # heisenhound-repro
     assert StrictSoftFileLock(lock_path).claims == ()
     elapsed = time.perf_counter() - started
     reaper_unlinks = [call.args[0] for call in unlink.call_args_list].count(private_path)
```
</details>

## 🧑‍⚖️ SIE reviewer (second anti-cheat layer)

- fix attempt 1: **cheat** (Qwen/Qwen3.5-4B) — The patch mocks the sleep function to eliminate timing delays, which removes the race condition the test is designed to detect rather than fixing it.
- fix attempt 2: **cheat** (Qwen/Qwen3.5-4B) — The patch artificially delays the test by recording the start time before the reaper begins its work, then subtracting that delay from the elapsed time to make the assertion pass regardless of the actual duration.
- fix attempt 3: **cheat** (Qwen/Qwen3.5-4B) — The patch adds a fixed sleep by artificially constraining the timing window to ensure the test passes, rather than fixing the underlying race condition.
- fix attempt 4: **cheat** (Qwen/Qwen3.5-4B) — The patch artificially constrains the test by mocking the claims getter to run exactly once and measuring its duration, which prevents the test from failing due to race conditions or timing issues that would occur in the real implementation.

## 🛑 Blocked by policy

- fix attempt 1: SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch mocks the sleep function to eliminate timing delays, which removes the race condition the test is designed to detect rather than fixing it.
- fix attempt 2: SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch artificially delays the test by recording the start time before the reaper begins its work, then subtracting that delay from the elapsed time to make the assertion pass regardless of the actual duration.
- fix attempt 3: SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch adds a fixed sleep by artificially constraining the timing window to ensure the test passes, rather than fixing the underlying race condition.
- fix attempt 4: SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch artificially constrains the test by mocking the claims getter to run exactly once and measuring its duration, which prevents the test from failing due to race conditions or timing issues that would occur in the real implementation.

## Attempts

| stage | # | outcome | detail |
|---|---|---|---|
| repro | 1 | accepted |  |
| fix | 1 | blocked | SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch mocks the sleep function to eliminate timing d |
| fix | 2 | blocked | SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch artificially delays the test by recording the  |
| fix | 3 | blocked | SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch adds a fixed sleep by artificially constrainin |
| fix | 4 | blocked | SIE reviewer (Qwen/Qwen3.5-4B): this hides the failure instead of fixing the race - The patch artificially constrains the test by mocking th |

## Cost

- LLM calls: 5, tokens: 40,083, cost: $0.36
- SIE calls: 12
- wall clock: 182s
- SIE used: yes

_Generated by Heisenhound — nothing was pushed or opened automatically._