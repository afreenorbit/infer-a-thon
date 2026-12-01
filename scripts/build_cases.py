"""Merge hand labels into the drafted cases -> bench/cases.yaml.

Labels were assigned by reading each fix commit's diff/message (the ground truth of *why* it
was flaky), never the failure log. Re-run after fetch_failures.py / scout_repro.py add logs.
"""
from pathlib import Path

import yaml

LABELS = {
    # 2026
    "memory": "environment", "local_cluster_redundant_kwarg": "concurrency", "chaos_rechunk": "timing",
    "collections_metadata": "nondeterminism", "many_Progress": "concurrency",
    "failure_during_worker_initialization": "concurrency", "RetireWorker_stress": "network",
    "steal_twice": "environment", "call_stack_future": "timing", "mixing_clients_same_scheduler": "concurrency",
    "failed_worker": "timing",
    # 2023-2024
    "server_comms_mark_active_handlers": "timing", "shutsdown_cleanly": "network",
    "restart_waits_for_new_workers": "network", "raise_on_incompatible_partitions": "environment",
    "Future_release_sync": "timing", "flaky_connect_recover_with_retry": "timing",
    "compute_per_key": "nondeterminism", "no_workers_timeout_queued": "timing",
    "subprocess_cluster_does_not_depend_on_lo": "timing", "resources_reset_after_cancelled_task": "concurrency",
    "close_connections": "timing", "popen_timeout": "environment", "adapt_then_manual": "timing",
    "spans": "environment", "worker_metrics": "environment", "spans-8132": "environment",
    "task_counter": "environment", "simple": "timing", "worker_metrics-8069": "nondeterminism",
    "send_metrics_to_scheduler": "nondeterminism", "single_executable_deprecated": "timing",
    "malloc_trim_threshold": "environment", "digests": "environment", "pause_while_spilling": "environment",
    "include_communication_in_occupancy": "timing", "wall_clock": "environment",
    # 2022
    "worker_who_has_clears_after_failed_conne": "concurrency", "async_task_group_call_later_executes_del": "timing",
    "gather_dep_one_worker_always_busy": "timing", "watch_requires_lock_to_run": "timing",
    "in_flight_lost_after_resumed": "concurrency", "dont_steal_long_running_tasks": "concurrency",
    "cancel_fire_and_forget": "timing", "worker_time_to_live": "timing", "as_completed_async_for_cancel": "timing",
    "reconnect": "resource_leak", "weakref_cache": "nondeterminism", "nanny_worker_port_range": "network",
    "remove_replicas_while_computing": "concurrency", "ucx_config_w_env_var": "network",
    "robust_to_bad_sizeof_estimates": "environment", "exit_callback": "timing", "no_reconnect": "concurrency",
    "close_gracefully": "concurrency", "workspace_concurrency": "environment", "get_partition": "nondeterminism",
    "dump_cluster_unresponsive_remote_worker": "timing", "drop_with_paused_workers_with_running_ta": "timing",
}

drafts = yaml.safe_load(Path("bench/cases.draft.yaml").read_text(encoding="utf-8"))
scout = {}
if Path("bench/results/scout.json").exists():
    import json
    scout = json.loads(Path("bench/results/scout.json").read_text())
cases = []
for d in drafts:
    if d["id"] not in LABELS:
        continue
    case = {k: d[k] for k in ("id", "pr", "fix_sha", "parent_sha", "nodeid")}
    case["cause"] = LABELS[d["id"]]
    for name in (f"logs/{d['id']}.log", f"logs/{d['id']}.local.log"):
        if Path("bench", name).exists():
            case["failure_log"] = name
            case["failure_source"] = Path("bench", name).read_text(encoding="utf-8").splitlines()[0].removeprefix("# source: ")
            break
    s = scout.get(d["id"])
    if s:
        case["reproducible_here"] = bool(0 < s["failed"] + s["errors"] < s["count"])
        case["notes"] = f"scout: {s['failed'] + s['errors']}/{s['count']} failed pre-fix on this machine"
    case["subject"] = d["subject"]
    cases.append(case)
Path("bench/cases.yaml").write_text(
    "# Hand-labelled flaky-test cases from dask/distributed (labels from the fix diff, see scripts/build_cases.py)\n"
    + yaml.safe_dump(cases, sort_keys=False, width=120), encoding="utf-8")
print(len(cases), "cases,", sum("failure_log" in c for c in cases), "with failure logs")
