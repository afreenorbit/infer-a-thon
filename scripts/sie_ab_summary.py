"""Summarise the with-vs-without-SIE runs -> bench/results/sie_ab/SUMMARY.md (+ summary.json).

Run 1 of each case/mode is the earlier committed report in bench/results/runs/ where one exists
(made with slightly older code); runs 2-3 (and run 1 where none existed) are in bench/results/sie_ab/.
"""
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AB = ROOT / "bench" / "results" / "sie_ab"
RUNS = ROOT / "bench" / "results" / "runs"
CASES = {
    "mixing": ("test_mixing_clients_same_scheduler (#9229)", {"sie": "mixing_claude.json", "nosie": "mixing_claude_nosie.json"}),
    "failedworker": ("test_failed_worker (#9227)", {"sie": "failedworker_claude.json", "nosie": "failedworker_claude_nosie.json"}),
    "issue6973": ("test_upload_directory (open #6973)", {"sie": "issue6973_claude.json"}),
    "issue6999": ("test_steal_reschedule_reset_in_flight_occupancy (open #6999)", {"sie": "issue6999_claude.json"}),
}


def load(case, mode):
    out = []
    prev = CASES[case][1].get(mode)
    if prev:
        out.append(("runs/" + prev, json.loads((RUNS / prev).read_text(encoding="utf-8"))))
    for f in sorted(AB.glob(f"{case}_{mode}_*.json")):
        out.append(("sie_ab/" + f.name, json.loads(f.read_text(encoding="utf-8"))))
    return out


def attempts(d, stage):
    return sum(1 for a in d.get("attempts") or [] if a.get("stage") == stage)


def rng(xs, fmt):
    if not xs:
        return "—"
    return f"{fmt(statistics.mean(xs))} ({fmt(min(xs))}–{fmt(max(xs))})"


def main():
    rows, agg = [], {"sie": [], "nosie": []}
    for case, (label, _) in CASES.items():
        for mode in ("sie", "nosie"):
            ds = load(case, mode)
            ok = [d for _, d in ds if d["status"] == "approved"]
            row = {
                "case": case, "label": label, "mode": mode, "n": len(ds), "verified": len(ok),
                "cost": [d.get("llm_cost_usd") or 0 for _, d in ds],
                "tokens": [d.get("llm_tokens") or 0 for _, d in ds],
                "seconds": [d.get("seconds") or 0 for _, d in ds],
                "repro_attempts": [attempts(d, "repro") for _, d in ds],
                "fix_attempts": [attempts(d, "fix") for _, d in ds],
                "files": [f for f, _ in ds],
            }
            rows.append(row)
            agg[mode].append(row)
    usd = lambda x: f"${x:.2f}"
    num = lambda x: f"{x:.1f}"
    k = lambda x: f"{x / 1000:.1f}k"
    mins = lambda x: f"{x / 60:.1f}"
    lines = ["# With vs without SIE (Claude Opus 5.5, dask/distributed, one run at a time)", "",
             "mean (min–max) over runs. Without SIE: no SIE triage context, and the CI-vs-local signature",
             "check is not enforced.", "",
             "| case | mode | verified | LLM cost | tokens | repro attempts | fix attempts | minutes |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['label']} | {'with SIE' if r['mode'] == 'sie' else 'without SIE'} | {r['verified']}/{r['n']} | "
                     f"{rng(r['cost'], usd)} | {rng(r['tokens'], k)} | {rng(r['repro_attempts'], num)} | "
                     f"{rng(r['fix_attempts'], num)} | {rng(r['seconds'], mins)} |")
    lines += ["", "| all cases | verified | LLM cost / run | tokens / run | repro attempts | fix attempts | minutes |",
              "|---|---|---|---|---|---|---|"]
    total = {}
    for mode in ("sie", "nosie"):
        rs = agg[mode]
        allv = lambda key: [x for r in rs for x in r[key]]
        n, v = sum(r["n"] for r in rs), sum(r["verified"] for r in rs)
        total[mode] = {"n": n, "verified": v, "cost": allv("cost"), "tokens": allv("tokens")}
        lines.append(f"| {'with SIE' if mode == 'sie' else 'without SIE'} | {v}/{n} | {rng(allv('cost'), usd)} | "
                     f"{rng(allv('tokens'), k)} | {rng(allv('repro_attempts'), num)} | {rng(allv('fix_attempts'), num)} | "
                     f"{rng(allv('seconds'), mins)} |")
    lines += ["", "Files: " + ", ".join(f for r in rows for f in r["files"]), ""]
    (AB / "SUMMARY.md").write_text("\n".join(lines), encoding="utf-8")
    (AB / "summary.json").write_text(json.dumps({"rows": rows, "total": total}, indent=1), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
