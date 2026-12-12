"""Measure early stopping and parallel runs on the full agent loop, with no LLM cost.

Each case replays fixed answers (reproducer, a fix that does NOT work, the real fix) through FlakeAgent, so every mode
sees exactly the same patches and only the run strategy changes:

    serial      every batch runs all N, one at a time (the behaviour before this change)
    early-stop  a batch ends once its verdict cannot change (fix: first failure; reproducer: too many passes)
    parallel    early-stop + `--workers 4` (pytest-xdist for Python, 4 processes at a time for JS/Java)

    python scripts/bench_speed.py [--cases toy_python,toy_js,toy_java,dask_failed_worker,java_emptyprops]

Writes bench/results/speed/<case>.json and bench/results/speed/SUMMARY.md.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from heisenhound import langs  # noqa: E402
from heisenhound.agent import FlakeAgent  # noqa: E402
from heisenhound.gitutil import git, is_clean  # noqa: E402
from heisenhound.llm import ScriptedLLM  # noqa: E402
from heisenhound.policy import ActionLog  # noqa: E402
from heisenhound.runner import PytestRunner  # noqa: E402
from heisenhound.sie_layer import FakeSIE  # noqa: E402

OUT = ROOT / "bench/results/speed"
SPEED_IN = ROOT / "bench/speed"
WORK = Path.home() / "heisenhound-work"
MODES = [("serial", False, 1), ("early-stop", True, 1), ("parallel", True, 4)]


def _toy_git(src: Path, tmp: Path) -> Path:
    repo = Path(tempfile.mkdtemp(prefix=src.name + "-", dir=tmp)) / src.name  # fresh copy per mode
    shutil.copytree(src, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "toy", identity=True)
    return repo


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def case_specs(tmp: Path) -> dict:
    """name -> function(workers) returning (repo, runner, lang, answers, ci_log, nodeid, runs, notes)."""
    import test_agent_java as TJ
    import test_agent_js as TS
    import toy_patches as P
    from test_speed import WRONG_FIX as PY_WRONG

    def toy_python(workers):
        repo = _toy_git(ROOT / "tests/toy_repo", tmp)
        return (repo, PytestRunner(repo, sys.executable, workers=workers), "python",
                [P.WEAK_REPRO, P.REPRO, PY_WRONG, P.FIX], P.CI_LOG, None, 10,
                "toy pytest test; weak reproducer, real reproducer, wrong fix (longer sleep), real fix")

    def toy_js(workers):
        repo = _toy_git(ROOT / "tests/toy_repo_js", tmp)
        runner = langs.RepeatRunner(repo, TS.CMD, langs.get("javascript"), timeout_s=120, workers=workers,
                                    env={"HH_TOY_COUNTER": str(tmp / "js_counter")})
        return (repo, runner, "javascript", [TS.REPRO, _read(SPEED_IN / "toy_js_wrong_fix.diff"), TS.FIX],
                TS.CI_LOG, TS.NODEID, 10, "toy node:test test; reproducer, wrong fix (longer sleep), real fix")

    def toy_java(workers):
        repo = _toy_git(ROOT / "tests/toy_repo_java", tmp)
        runner = langs.RepeatRunner(repo, TJ.CMD, langs.get("java"), timeout_s=120, prepare=TJ.PREPARE,
                                    workers=workers, env={"HH_TOY_COUNTER": str(tmp / "java_counter")})
        return (repo, runner, "java", [TJ.REPRO, _read(SPEED_IN / "toy_java_wrong_fix.diff"), TJ.FIX],
                TJ.CI_LOG, TJ.NODEID, 10, "toy JUnit 5 test; reproducer, wrong fix (longer sleep), real fix")

    def dask_failed_worker(workers):
        repo = WORK / "wt/failed_worker"
        py = WORK / "distributed/.venv/Scripts/python.exe"
        if not py.exists():
            py = WORK / "distributed/.venv/bin/python"
        runner = PytestRunner(repo, str(py), ["--runslow"], workers=workers)
        return (repo, runner, "python",
                [_read(ROOT / "bench/replay/failed_worker/repro.diff"),
                 _read(ROOT / "bench/results/prompt_only/failed_worker/agent_fix.diff"),
                 _read(ROOT / "bench/replay/failed_worker/fix.diff")],
                _read(ROOT / "bench/logs/failed_worker.local.log"), "distributed/tests/test_actor.py::test_failed_worker",
                20, "real dask test; Claude's reproducer, the prompt-only agent's real wrong fix, Claude's real fix")

    def java_emptyprops(workers):
        repo = WORK / "wt/java2_emptyprops"
        r = json.loads(_read(ROOT / "bench/results/multilang/emptyprops_claude.json"))
        cp = _read(WORK / "java2_cp.txt").strip()
        jar = Path.home() / ".m2/repository/org/junit/platform/junit-platform-console-standalone/1.14.4/" \
                            "junit-platform-console-standalone-1.14.4.jar"
        cmd = (f"java -jar '{jar}' execute -cp 'target\\test-classes;target\\classes;{cp}' --select-method "
               "'org.apache.commons.collections4.properties.EmptyPropertiesTest#testStoreToOutputStream' "
               "--disable-banner --disable-ansi-colors --details=tree")
        skips = " ".join(f"'-D{k}=true'" for k in ("rat.skip", "japicmp.skip", "animal.sniffer.skip", "checkstyle.skip",
                                                    "spotbugs.skip", "jacoco.skip", "maven.javadoc.skip", "pmd.skip",
                                                    "cpd.skip"))
        prep = f"mvn -q -o test-compile '-Dmaven.compiler.release=8' {skips}"
        runner = langs.RepeatRunner(repo, cmd, langs.get("java"), timeout_s=120, prepare=prep, workers=workers)
        return (repo, runner, "java",
                [r["repro_diff"], _read(SPEED_IN / "emptyprops_wrong_fix.diff"), r["fix_diff"]],
                _read(ROOT / "bench/multilang/java2/ci.log"),
                "src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java::testStoreToOutputStream",
                20, "real commons-collections test; Claude's reproducer, a hand-written wrong fix (flush before "
                    "comparing), Claude's real fix")

    return {f.__name__: f for f in (toy_python, toy_js, toy_java, dask_failed_worker, java_emptyprops)}


def run_case(name: str, make, tmp: Path) -> dict:
    rows = []
    for mode, early, workers in MODES:
        repo, runner, lang, answers, ci_log, nodeid, runs, notes = make(workers)
        if not is_clean(repo):
            raise SystemExit(f"{repo} is not clean; restore it first")
        llm = ScriptedLLM([f"```diff\n{a.strip()}\n```\nReplayed." for a in answers])
        agent = FlakeAgent(repo, FakeSIE(), llm, runner, runs=runs, use_sie=False, commit=False,
                           action_log=ActionLog(tmp / f"{name}_{mode}.jsonl"), lang=lang, early_stop=early)
        print(f"[{name}] {mode} ...", flush=True)
        rep = agent.run(ci_log, nodeid)
        stages = []
        for a in rep.attempts:
            for st, label in zip(a.stats, ("run", "without repro")):
                stages.append({"stage": a.stage, "attempt": a.n, "outcome": a.outcome,
                               "which": label if a.stage == "fix" else "run", "count": st["count"],
                               "planned": st.get("planned", st["count"]), "failed": st["failed"] + st["errors"],
                               "seconds": st["seconds"], "stopped_early": st.get("stopped_early", False)})
        row = {"mode": mode, "early_stop": early, "workers": workers, "status": rep.status, "message": rep.message[:200],
               "outcomes": [a.outcome for a in rep.attempts], "seconds": rep.seconds,
               "confirm": {k: rep.baseline.get(k) for k in ("count", "failed", "seconds")} if rep.baseline else None,
               "stages": stages,
               "accepted": {"repro": _brief(rep.repro), "fix_with_repro": _brief(rep.fix_with_repro),
                            "fix_without_repro": _brief(rep.fix_without_repro)}}
        print(f"   -> {rep.status} in {rep.seconds:.0f}s  {row['outcomes']}", flush=True)
        if not is_clean(repo):
            git(repo, "checkout", "--", ".")  # Windows .gitattributes noise; the agent restored the content
        rows.append(row)
    same = len({(r["status"], tuple(r["outcomes"])) for r in rows}) == 1
    result = {"case": name, "notes": notes, "runs": runs, "same_verdict_all_modes": same, "modes": rows,
              "machine": {"cpus": os.cpu_count(), "platform": sys.platform}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def _brief(d):
    return {k: d.get(k) for k in ("count", "failed", "seconds")} if d else None


def summary(results: list[dict]) -> str:
    lines = ["# Speed: early stopping and parallel runs", "",
             "Generated by `python scripts/bench_speed.py`. Each case replays the same answers in every mode, so only "
             "the run strategy changes. Times are wall-clock seconds for the whole agent loop on one Windows laptop "
             f"({results[0]['machine']['cpus']} logical CPUs). One run per mode.", "",
             "| case | N | serial | early-stop | parallel (4) | same verdict | wrong fix: runs used (serial → early-stop) |",
             "|---|---|---|---|---|---|---|"]
    for r in results:
        by = {m["mode"]: m for m in r["modes"]}

        def wrong(mode):
            st = [s for s in by[mode]["stages"] if s["stage"] == "fix" and s["outcome"] == "still_failing"]
            return sum(s["count"] for s in st)
        t = {m: by[m]["seconds"] for m in by}
        lines.append(f"| {r['case']} | {r['runs']} | {t['serial']:.0f} s | {t['early-stop']:.0f} s "
                     f"({t['serial'] / max(t['early-stop'], 1e-9):.1f}×) | {t['parallel']:.0f} s "
                     f"({t['serial'] / max(t['parallel'], 1e-9):.1f}×) | {'yes' if r['same_verdict_all_modes'] else '**no**'} "
                     f"| {wrong('serial')} → {wrong('early-stop')} |")
    lines += ["", "## Per stage", ""]
    for r in results:
        lines += [f"### {r['case']}", "", r["notes"], "", "| mode | confirm | stages (failed/ran of planned, seconds) | status |",
                  "|---|---|---|---|"]
        for m in r["modes"]:
            c = m["confirm"] or {}
            st = "; ".join(f"{s['stage']}#{s['attempt']}{' w/o repro' if s['which'] == 'without repro' else ''} "
                           f"{s['failed']}/{s['count']} of {s['planned']}{' (stopped)' if s['stopped_early'] else ''}, "
                           f"{s['seconds']:.0f} s" for s in m["stages"])
            lines.append(f"| {m['mode']} | {c.get('failed')}/{c.get('count')}, {c.get('seconds') or 0:.0f} s | {st} | "
                         f"{m['status']} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="toy_python,toy_js,toy_java,dask_failed_worker,java_emptyprops")
    args = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="hh-speed-"))
    specs = case_specs(tmp)
    for name in args.cases.split(","):
        run_case(name, specs[name], tmp)
    results = [json.loads((OUT / f"{n}.json").read_text(encoding="utf-8")) for n in specs if (OUT / f"{n}.json").exists()]
    (OUT / "SUMMARY.md").write_text(summary(results), encoding="utf-8")
    print("wrote", OUT / "SUMMARY.md")


if __name__ == "__main__":
    main()
