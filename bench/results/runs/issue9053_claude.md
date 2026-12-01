# ✅ Heisenhound report: `distributed/tests/test_client.py::test_computation_object_code_dask_compute`

**Status:** `approved` — verified fix approved and committed on heisenhound/test_computation_object_code_dask_compute

## Evidence

| step | result |
|---|---|
| baseline (as-is) | 0/20 failed (6022s) |
| with reproducer | 20/20 failed (160s) |
| signature vs CI | ✅ match (0.83) — signature similarity 0.83 matches (0.75) |
| fix **with** reproducer | 0/20 failed (106s) |
| fix without reproducer | 0/20 failed (105s) |

## Diagnosis (SIE)

**Likely cause:** `test_order` (0.80), `environment` (0.20), `concurrency` (0.00)

**Facts extracted from the CI log:**

- *function name*: `runtestprotocol`, `test_computation_object_code_dask_compute`, `fetch_comp_code`
- *file path*: `distributed/tests/test_client.py`
- *error message*: `AssertionError`

**Similar past flaky fixes in this repo:**

- `9b8f3b8840` Fix flaky test_asyncprocess.py::test_simple (#8085) (score 0.87)
- `091dd3e8c2` Fix flaky test_workspace_concurrency (#5690) (score 0.49)
- `4633e6e263` Fix flaky test_worker_metrics (#8069) (score 0.48)

**CI failure signature:**

```
test_computation_object_code_dask_compute :: AssertionError :: assert 2 == 1 | +  where 2 = len((SourceCode(code='def pytest_runtest_protocol(item, nextitem):\n    """\n    Run the test protocol.\n\n    Note: when teardown fails, two reports are generated for the case, one for\n    the test case and the other for the teardown error.\n    """\n    reruns = get_reruns_count(item)\n    if reruns is None:\n        # global setting is not specified, and this test is not marked with\n        # flaky\n        return\n\n    # while this doesn\'t need to be run with every item, it will fail on the\n    # first item if necessary\n    check_options(item.session.config)\n    delay = get_reruns_delay(item)\n    parallel = not is_master(item.config)\n    db = item.session.config.failures_db\n    item.execution_count = db.get_test_failures(item.nodeid)\n    db.set_test_reruns(item.nodeid, reruns)\n\n    if item.execution_count > reruns:\n        return True\n\n    need_to_run = True\n    while need_to_run:\n        item.execution_count += 1\n        item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)\n        reports = runtestprotocol(item, nextitem=nextitem, log=False)\n\n        for report in reports:  # 3 reports: setup, call, teardown\n            report.rer...trigger rerun\n        else:\n            need_to_run = False\n\n        item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)\n\n    return True\n', lineno_frame=566, lineno_relative=29, filename='/home/sandro/devel/distributed/.py313/lib64/python3.13/site-packages/pytest_rerunfailures.py'), SourceCode(code='def test_computation_object_code_dask_compute(client):\n    pytest.importorskip("numpy")\n    da = pytest.importorskip("dask.array")\n\n    with dask.config.set({"distributed.diagnostics.computations.nframes": 2}):\n        x = da.ones((10, 10), chunks=(3, 3))\n        x.sum().compute()\n\n    test_function_code = inspect.getsource(test_computation_object_code_dask_compute)\n\n    def fetch_comp_code(dask_scheduler):\n        computations = list(dask_scheduler.computations)\n        assert len(computations) == 1\n        comp = computations[0]\n        assert len(comp.code) == 1\n        return comp.code[0]\n\n    code = client.run_on_scheduler(fetch_comp_code)\n    assert len(code) == 1\n    assert code[0].code == test_function_code\n', lineno_frame=7097, lineno_relative=6, filename='/home/sandro/devel/distributed/distributed/tests/test_client.py'))) :: test_client.py
```

## Fix

The reproducer's `client.submit(...)` reaches the scheduler before `x.sum().compute()` and leaves its own `Computation` behind. That makes the test depend on which computation the sum's graph lands in. If the submit's computation is still open, the sum is merged into it, so `comp.code` has two entries (assert 2 == 1). If it has closed, there are two computations and `len(computations) == 1` fails.



The fix clears the scheduler's `computations` right before the compute, so the sum always starts its own fresh `Computation`. The outcome no longer depends on when the earlier future's release message arrives. `run_on_scheduler` does not submit a graph, so it creates no computation itself, and every assertion stays as it was.

```diff
diff --git a/distributed/tests/test_client.py b/distributed/tests/test_client.py
index 5cbf552f..468012d6 100644
--- a/distributed/tests/test_client.py
+++ b/distributed/tests/test_client.py
@@ -7245,6 +7245,10 @@ def test_computation_object_code_dask_compute(client):
 
     with dask.config.set({"distributed.diagnostics.computations.nframes": 2}):
         x = da.ones((10, 10), chunks=(3, 3))
+        # Drop computations left by earlier activity on this client, so the next
+        # graph always starts a fresh Computation. Otherwise it could be merged into
+        # a still-open one, depending on whether the earlier future was released yet.
+        client.run_on_scheduler(lambda dask_scheduler: dask_scheduler.computations.clear())
         x.sum().compute()
 
     test_function_code = inspect.getsource(test_computation_object_code_dask_compute)
```

<details><summary>Reproducer used for verification (not committed)</summary>

```diff
diff --git a/distributed/tests/test_client.py b/distributed/tests/test_client.py
index 5cbf552f..0f823bc2 100644
--- a/distributed/tests/test_client.py
+++ b/distributed/tests/test_client.py
@@ -7242,6 +7242,7 @@ async def test_computation_store_annotations(c, s, a):
 def test_computation_object_code_dask_compute(client):
     pytest.importorskip("numpy")
     da = pytest.importorskip("dask.array")
+    assert client.submit(lambda: 1, pure=False).result() == 1  # heisenhound-repro
 
     with dask.config.set({"distributed.diagnostics.computations.nframes": 2}):
         x = da.ones((10, 10), chunks=(3, 3))
```
</details>

## Attempts

| stage | # | outcome | detail |
|---|---|---|---|
| repro | 1 | accepted |  |
| fix | 1 | accepted |  |

## Cost

- LLM calls: 2, tokens: 13,285, cost: $0.11
- SIE calls: 2
- wall clock: 6436s
- SIE used: yes

## Next step (human)

Committed `ba1c9a8210` on `heisenhound/test_computation_object_code_dask_compute`. To open a draft PR:

```bash
git push -u origin heisenhound/test_computation_object_code_dask_compute && gh pr create --draft --title "Fix flaky test_computation_object_code_dask_compute" --body-file .heisenhound/report.md
```

_Generated by Heisenhound — nothing was pushed or opened automatically._