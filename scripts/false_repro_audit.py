"""How often is an LLM-written reproducer the WRONG bug, and does the SIE check catch it?

Population: every recorded reproducer attempt on a real repo (dask/distributed) that failed >= 90% of its runs,
i.e. one that an agent WITHOUT the CI-vs-local check would have accepted (repro_threshold = 0.9). Hand-written
replays and the toy repo are excluded. Sources: bench/results/{runs,sie_ab,sie_ab_groq,serverless_e2e}.

Labels are by hand and independent of the checker: an attempt is the SAME bug as CI only if it raises the same
exception, at the same failing source line, with the measured value on the same side of the expected range, and
the failure is raised by the project's code rather than by lines the reproducer itself added. Everything in
DIFFERENT below was labelled by reading the CI failure and the local failure side by side (columns printed);
every other attempt in the population was read the same way and is the same bug.

Then the CURRENT check (signature.best_match, real SIE) is run on every attempt and compared with the labels.

    python scripts/false_repro_audit.py        # writes bench/results/false_repro_audit/{audit.json,SUMMARY.md}
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from heisenhound.agent import FlakeAgent  # noqa: E402
from heisenhound.config import Settings  # noqa: E402
from heisenhound.logparse import Failure, parse_log  # noqa: E402
from heisenhound.sie_layer import make_sie  # noqa: E402
from heisenhound.signature import MIN_MATCH_FRACTION, best_match  # noqa: E402

CI_LOG = {
    "test_mixing_clients_same_scheduler": "bench/replay/mixing_clients/ci.log",
    "test_failed_worker": "bench/logs/failed_worker.local.log",
    "test_upload_directory": "bench/real/issue_6973/ci.log",
    "test_steal_reschedule_reset_in_flight_occupancy": "bench/real/issue_6999/ci.log",
    "test_computation_object_code_dask_compute": "bench/real/issue_9053/ci.log",
    "test_memory": "bench/logs/memory.log",
}
SOURCES = ["runs", "sie_ab", "sie_ab_groq", "serverless_e2e"]
SKIP = ("toy", "replay")  # toy repo demo + hand-written replays are not LLM reproducers on a real repo

# (file stem, attempt n) -> why it is a DIFFERENT bug than CI's. Everything else in the population is the same bug.
DIFFERENT = {
    ("runs/issue9053_claude", 1): "fails on `assert len(computations) == 1`; CI failed on `assert len(code) == 1` (same message, different assert)",
    ("runs/issue9053_claude_strict", 1): "fails on `assert len(computations) == 1`, CI on `assert len(code) == 1`",
    ("runs/issue9053_claude_strict", 3): "fails on `assert len(computations) == 1`, CI on `assert len(code) == 1`",
    ("runs/issue9053_claude_strict", 4): "the failing assert is CI's own `assert len(code) == 1` copied into the reproducer: failure raised by reproducer code",
    ("runs/memory_claude_false_repro", 1): "reads unmanaged_recent = 0 B (< 150 MiB); CI read 171.7 MiB (> 170 MiB): opposite side of the range",
    ("runs/mixing_clients_groq", 1): "AttributeError: Client has no attribute `_submit` (invented API); CI: FutureCancelledError",
    ("runs/mixing_clients_groq", 2): "AttributeError: Scheduler has no attribute `handle_task` (invented API); CI: FutureCancelledError",
    ("sie_ab_groq/mixing_nosie_1", 2): "AttributeError: `time.sleep` is a builtin without `.sleep` (invented API); CI: FutureCancelledError",
    ("sie_ab_groq/issue6973_sie_1", 3): "AttributeError: Worker has no attribute `restart` (invented API); CI: KeyError",
}
# Mixed: the sampled local failures include both CI's failure and another one. `best_match` accepts when ANY sampled
# failure matches CI, so these pass; whether CI's failure is the common one is unknown.
MIXED = {
    ("sie_ab_groq/memory_sie_1", 3): "2 sampled failures: `unmanaged_recent` out of range (CI's failure) and `spilled` out of range (not CI's)",
}
# Rules that were added AFTER seeing these particular cases (so they are not an independent test of the check).
TUNED_AFTER = {("runs/issue9053_claude", 1), ("runs/issue9053_claude_strict", 1), ("runs/issue9053_claude_strict", 3),
               ("runs/issue9053_claude_strict", 4), ("runs/memory_claude_false_repro", 1)}

FIELDS = {f.name for f in dataclasses.fields(Failure)}


def to_failure(d: dict) -> Failure:
    d = {k: v for k, v in d.items() if k in FIELDS}
    d["frames"] = [tuple(x) for x in d.get("frames") or []]
    return Failure(**d)


def main() -> None:
    sie = make_sie(Settings.from_env())
    rows = []
    for src in SOURCES:
        for f in sorted((ROOT / "bench/results" / src).glob("*.json")):
            if any(s in f.name for s in SKIP) or f.name.startswith(("posthoc", "SUMMARY")):
                continue
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(r, dict) or "attempts" not in r:
                continue
            test = r["nodeid"].split("::")[-1]
            if test not in CI_LOG:
                continue
            ci = FlakeAgent._pick_failure(parse_log((ROOT / CI_LOG[test]).read_text(encoding="utf-8", errors="replace")),
                                          r["nodeid"])
            for a in r["attempts"]:
                if a["stage"] != "repro":
                    continue
                for s in a.get("stats", []):
                    if s["fail_rate"] < 0.9 or not s["failures"]:
                        continue
                    local = [to_failure(x) for x in s["failures"]]
                    key = (f"{src}/{f.stem}", a["n"])
                    same_bug = key not in DIFFERENT and key not in MIXED
                    m = best_match(ci, local, sie)
                    rows.append({
                        "file": f"{src}/{f.name}", "attempt": a["n"], "test": test, "model": "groq" if "groq" in f.name or src == "sie_ab_groq" else "claude",
                        "mode": "no-SIE" if not r.get("use_sie") else "SIE",
                        "fail_rate": s["fail_rate"], "recorded_outcome": a["outcome"],
                        "ci_exception": ci.exception, "ci_line": ci.failing_line[:80],
                        "local_exception": local[0].exception, "local_line": local[0].failing_line[:80],
                        "hand_label": "same bug" if same_bug else ("MIXED" if key in MIXED else "DIFFERENT bug"),
                        "why_different": DIFFERENT.get(key, MIXED.get(key, "")),
                        "tuned_after_seeing": key in TUNED_AFTER,
                        "current_check_says_same": m.same, "match_fraction": round(m.fraction, 2), "match_fraction": round(m.fraction, 2), "current_check_reason": m.reason[:140]})
    out = ROOT / "bench/results/false_repro_audit"
    out.mkdir(parents=True, exist_ok=True)
    (out / "audit.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")

    n = len(rows)
    wrong = [x for x in rows if x["hand_label"] == "DIFFERENT bug"]
    mixed = [x for x in rows if x["hand_label"] == "MIXED"]
    right = [x for x in rows if x["hand_label"] == "same bug"]
    caught = [x for x in wrong if not x["current_check_says_same"]]
    falsely_blocked = [x for x in right if not x["current_check_says_same"]]
    indep = [x for x in wrong if not x["tuned_after_seeing"]]
    indep_caught = [x for x in indep if not x["current_check_says_same"]]
    by_model = {}
    for x in rows:
        b = by_model.setdefault(x["model"], [0, 0])
        b[0] += 1
        b[1] += x["hand_label"] == "DIFFERENT bug"
    lines = [
        "# False-reproduction audit",
        "",
        "Population: every recorded LLM reproducer attempt on dask/distributed that failed >= 90% of its runs, so an agent "
        "**without** the CI-vs-local check would have accepted it. Hand labels by exception, failing line and value side; "
        "see `scripts/false_repro_audit.py`.",
        "",
        f"- Attempts an unchecked agent would accept: **{n}**",
        f"- Of those, **the wrong bug: {len(wrong)} ({100 * len(wrong) / n:.0f}%)**; the same bug as CI: {len(right)}; "
        f"mixed (CI's failure plus another one): {len(mixed)}",
        f"- Wrong-bug attempts blocked by the current SIE check: **{len(caught)} of {len(wrong)}**",
        f"- Mixed attempts blocked by the current check (min match fraction {MIN_MATCH_FRACTION:.0%}; before the fraction rule it was accepted): "
        f"**{sum(not x['current_check_says_same'] for x in mixed)} of {len(mixed)}**",
        f"- Right-bug attempts blocked by mistake: **{len(falsely_blocked)} of {len(right)}**",
        f"- Of the {len(wrong)}, {len(indep)} are not cases the rules were written for (invented-API exceptions); "
        f"the check caught {len(indep_caught)} of them. The other {len(wrong) - len(indep)} are the #9053 and `test_memory` cases "
        "that led to the same-line and same-side rules, so they are a regression check, not an independent test.",
        "",
        "| model | attempts accepted without the check | of which the wrong bug |",
        "|---|---|---|",
    ]
    for k, (a, b) in sorted(by_model.items()):
        lines.append(f"| {k} | {a} | {b} ({100 * b / a:.0f}%) |")
    def rule(x):
        r = x["current_check_reason"]
        return ("different exception" if r.startswith("different exception") else "different failing line" if r.startswith("different failing")
                else "raised by reproducer code" if "reproducer" in r else "value on the other side" if "other side" in r
                else "embedding similarity below threshold" if "below threshold" in r else "accepted")
    by_rule = {}
    for x in caught:
        by_rule[rule(x)] = by_rule.get(rule(x), 0) + 1
    scores = sorted(float(x["current_check_reason"].split()[2]) for x in right if x["current_check_reason"].startswith("signature similarity"))
    lines += ["", "## Which part of the check blocked them", ""]
    lines += [f"- {k}: {v}" for k, v in sorted(by_rule.items(), key=lambda kv: -kv[1])]
    lines += ["",
              "**Honest reading:** every wrong-bug attempt was stopped by the structured comparison of the parsed failures "
              "(exception, failing line, value side, tag), none by the SIE embedding-similarity gate. The embedding gate "
              f"(threshold 0.75) passed all {len(scores)} right-bug attempts that reached it (similarity min {scores[0]:.2f}, "
              f"median {scores[len(scores) // 2]:.2f}), but this audit cannot show that it adds anything: no wrong attempt "
              "got that far. The blocking power measured here comes from comparing the parsed failures (plain "
              "regex parsing, no SIE call); SIE enters only through the similarity gate. In `--no-sie` mode the whole "
              "check is switched off, which is why the with/without-SIE runs differ." if scores else "",
              "", "Attempts are not independent: the same case was run several times, so read the counts as a tally, not a rate.",
              "", "## The wrong-bug attempts", "", "| run | attempt | why it is a different bug | blocked by |", "|---|---|---|---|"]
    for x in wrong:
        lines.append(f"| `{x['file']}` | {x['attempt']} | {x['why_different']} | {rule(x)} |")
    if falsely_blocked:
        lines += ["", "## Right-bug attempts the check blocked", ""]
        lines += [f"- `{x['file']}` attempt {x['attempt']}: {x['current_check_reason']}" for x in falsely_blocked]
    if mixed:
        lines += ["", "## Mixed attempts (not counted as wrong)", ""]
        lines += [f"- `{x['file']}` attempt {x['attempt']}: {x['why_different']}. The check accepts when any sampled failure matches CI." for x in mixed]
    (out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
