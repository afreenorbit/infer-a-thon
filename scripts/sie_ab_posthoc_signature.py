"""Post-hoc: would the accepted no-SIE reproducers have passed the CI-vs-local signature check?

Without SIE the agent does not enforce the check, so we run it afterwards on each saved report's
reproducer failures (real SIE). Writes bench/results/sie_ab/posthoc_signature.json.
"""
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
from heisenhound.signature import best_match  # noqa: E402

LOGS = {
    "mixing": "bench/replay/mixing_clients/ci.log",
    "failedworker": "bench/logs/failed_worker.local.log",
    "issue6973": "bench/real/issue_6973/ci.log",
    "issue6999": "bench/real/issue_6999/ci.log",
}
PREV = {"mixing": "bench/results/runs/mixing_claude_nosie.json",
        "failedworker": "bench/results/runs/failedworker_claude_nosie.json"}
FIELDS = {f.name for f in dataclasses.fields(Failure)}


def to_failure(d):
    d = {k: v for k, v in d.items() if k in FIELDS}
    d["frames"] = [tuple(x) for x in d.get("frames") or []]
    return Failure(**d)


def main():
    sie = make_sie(Settings.from_env())
    out = []
    for case, log in LOGS.items():
        files = ([ROOT / PREV[case]] if case in PREV else []) + sorted((ROOT / "bench/results/sie_ab").glob(f"{case}_nosie_*.json"))
        for f in files:
            r = json.loads(f.read_text(encoding="utf-8"))
            if not r.get("repro"):
                continue
            ci = FlakeAgent._pick_failure(parse_log((ROOT / log).read_text(encoding="utf-8", errors="replace")), r["nodeid"])
            m = best_match(ci, [to_failure(x) for x in r["repro"]["failures"]], sie)
            row = {"case": case, "file": str(f.relative_to(ROOT)).replace("\\", "/"), "status": r["status"],
                   "same": m.same, "score": round(m.score, 3), "reason": m.reason}
            out.append(row)
            print(row)
    (ROOT / "bench/results/sie_ab/posthoc_signature.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
