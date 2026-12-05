"""Regenerate every image in docs/img/ from committed evidence (no hand-made pictures).

    python scripts/make_readme_images.py [--upstream-repo ../distributed]

* evidence.png      run counts per step for the three real cases (bench/results/runs/*.json)
* benchmark.png     retrieval Hit@3 and cause-classification accuracy (bench/results/*.json)
* run-*.svg         the CLI's real output for a run (bench/results/runs/cli/*.txt), re-coloured
                    with the same rules the CLI uses live
* approval.svg      the human y/N gate (bench/results/approval/*.txt)
* blocked.svg       the command policy table (bench/results/safety/blocked_actions.md)
* fix-vs-upstream.svg  Heisenhound's fix next to the maintainers' fix (needs the target repo)
* sie-value.png     with vs without SIE: cheats caught, secrets removed, triage top-3 (bench/results_experiments/)
* sie-reviewer.svg, sie-redact.svg, run-guarded.svg   real CLI output of the two SIE guardrails (bench/results/guarded_e2e/)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from rich.columns import Columns  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.syntax import Syntax  # noqa: E402
from rich.text import Text  # noqa: E402

OUT = Path("docs/img")
RUNS = Path("bench/results/runs")

# Reference palette (dataviz skill, light mode)
SURFACE, INK, INK_2, MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#8a8984", "#e4e3df"
SERIES_1 = "#2a78d6"   # single-series bars
SERIES_2 = "#eb6834"   # the one emphasised comparison bar

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK_2,
    "xtick.color": INK_2, "ytick.color": INK_2, "axes.titlecolor": INK, "figure.facecolor": SURFACE,
    "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
})


def _rate(d: dict | None) -> tuple[float, str]:
    if not d:
        return 0.0, "—"
    bad = d["failed"] + d["errors"] + d.get("reruns", 0)
    n = d["count"] + d.get("reruns", 0)
    return 100 * bad / n, f"{bad}/{n}"


def _bars(ax, labels, values, texts, colors, ylim=100, ylabel=""):
    xs = range(len(values))
    ax.bar(xs, values, width=0.58, color=colors, edgecolor=SURFACE, linewidth=2, zorder=3)
    for x, v, t in zip(xs, values, texts):
        ax.text(x, v + ylim * 0.025, t, ha="center", va="bottom", color=INK, fontsize=9.5, fontweight="bold")
    ax.set_xticks(list(xs), labels, fontsize=8.6)
    ax.set_ylim(0, ylim * 1.15)
    ax.set_ylabel(ylabel)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8, zorder=0)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(axis="y", length=0)


def evidence_chart() -> None:
    cases = [("mixing_claude.json", "test_mixing_clients_same_scheduler\n(upstream #9229)"),
             ("failedworker_claude.json", "test_failed_worker\n(upstream #9227)"),
             ("memory_claude_v2.json", "test_memory\n(upstream #9404)"),
             ("issue6973_claude.json", "test_upload_directory\n(open, unfixed #6973)"),
             ("issue6999_claude.json", "test_steal_reschedule_...\n(open, unfixed #6999)")]
    steps = [("baseline", "as-is"), ("repro", "with\nreproducer"), ("fix_with_repro", "fix +\nreproducer"),
             ("fix_without_repro", "fix\nalone")]
    fig, axes = plt.subplots(1, len(cases), figsize=(19, 3.9), sharey=True)
    for ax, (fname, title) in zip(axes, cases):
        r = json.loads((RUNS / fname).read_text(encoding="utf-8"))
        vals, texts = zip(*[_rate(r.get(k)) for k, _ in steps])
        colors = [SERIES_1 if k != "repro" else SERIES_2 for k, _ in steps]
        _bars(ax, [l for _, l in steps], vals, texts, colors, ylabel="% of runs failing" if ax is axes[0] else "")
        ax.set_title(title, fontsize=9, loc="left", color=INK)
    fig.suptitle("5 real dask/distributed flaky tests: forced to fail every time, then fixed — proven by re-running",
                 x=0.01, ha="left", fontsize=11.5, fontweight="bold", color=INK)
    fig.text(0.01, 0.005, "Claude Opus 5.5 · 20–30 pytest runs per step · source: bench/results/runs/*.json",
             fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.94))
    fig.savefig(OUT / "evidence.png", dpi=160)
    plt.close(fig)


def benchmark_chart(bench_dir: Path) -> None:
    tri = json.loads((bench_dir / "triage.json").read_text(encoding="utf-8"))["summary"]
    ret = json.loads((bench_dir / "retrieval.json").read_text(encoding="utf-8"))["summary"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(14, 4.0), gridspec_kw={"width_ratios": [1, 2.4]})
    r_vals = [100 * ret["dense"]["hit@3"], 100 * ret["dense+rerank"]["hit@3"]]
    _bars(a1, ["SIE dense", "SIE dense\n+ rerank"], r_vals, [f"{v:.0f}%" for v in r_vals],
          [SERIES_1, SERIES_2], ylabel="Hit@3 (%)")
    a1.set_title(f"Past-fix retrieval, no leakage (n={ret['dense']['n']})", loc="left", fontsize=10)
    short = {  # summary key -> axis label (explicit, so the new rows never collapse into one name)
        "SIE (RealSIE)": "SIE GLiClass\n(zero-shot)",
        "SIE kNN (RealSIE)": "SIE kNN\n(log)",
        "keyword baseline": "keywords",
        "SIE kNN log+test source (RealSIE)": "SIE kNN\n(log + test src)",
        "SIE kNN log+source + keywords (fusion)": "kNN + keywords\n(fusion)",
    }
    names, top1, top3 = [], [], []
    for k, v in tri.items():
        if k == "majority_class":
            continue
        if k.startswith("LLM raw-log"):
            label, is_llm_one = "LLM\n(raw log, 1 label)", True
        elif k.startswith("LLM"):
            label, is_llm_one = "LLM ranked\n(log + test src)", False
        else:
            label, is_llm_one = short.get(k, k), False
        names.append(label)
        top1.append(100 * v["top1"])
        top3.append(None if is_llm_one else 100 * v["top3"])
    maj = 100 * tri["majority_class"]["top1"]
    xs = list(range(len(names)))
    w = 0.36
    a2.bar([x - w / 2 for x in xs], top1, width=w, color=SERIES_1, edgecolor=SURFACE, linewidth=2, zorder=3,
           label="top-1")
    a2.bar([x + w / 2 for x, t in zip(xs, top3) if t is not None], [t for t in top3 if t is not None], width=w,
           color=SERIES_2, edgecolor=SURFACE, linewidth=2, zorder=3, label="top-3")
    for x, t1, t3 in zip(xs, top1, top3):
        a2.text(x - w / 2, t1 + 2.5, f"{t1:.0f}%", ha="center", fontsize=9, fontweight="bold", color=INK, zorder=5,
                bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1.5))
        a2.text(x + w / 2, (t3 or 0) + 2.5, f"{t3:.0f}%" if t3 is not None else "n/a", ha="center",
                fontsize=9, fontweight="bold" if t3 is not None else "normal", color=INK if t3 is not None else MUTED)
    a2.set_xticks(xs, names, fontsize=8.6)
    a2.set_ylim(0, 115)
    a2.set_ylabel("accuracy (%)")
    a2.yaxis.grid(True, color=GRID, linewidth=0.8, zorder=0)
    for sp in ("top", "right", "left"):
        a2.spines[sp].set_visible(False)
    a2.tick_params(axis="y", length=0)
    a2.legend(frameon=False, loc="upper left", fontsize=8.5, ncol=2)
    a2.axhline(maj, color=INK_2, linewidth=1.2, linestyle=(0, (4, 3)), zorder=2)
    a2.set_title(f"Cause classification vs hand labels (n={tri['majority_class']['n']})\n"
                 f"dashed line: top-1 of always guessing '{tri['majority_class']['label']}' = {maj:.0f}%",
                 loc="left", fontsize=10)
    fig.text(0.01, 0.01, f"real dask/distributed failures · source: {bench_dir.as_posix()}/{{retrieval,triage}}.json",
             fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(OUT / "benchmark.png", dpi=160)
    plt.close(fig)


def sie_value_chart() -> None:
    """Three panels, each 'without SIE' (grey) vs 'with SIE' (blue), from the experiment result files."""
    exp = Path("bench/results_experiments")
    g = json.loads((exp / "guardrail.json").read_text(encoding="utf-8"))["table"]
    red = json.loads((exp / "redact.json").read_text(encoding="utf-8"))["summary"]
    tri = json.loads((exp / "triage_sie_llm" / "triage.json").read_text(encoding="utf-8"))
    claude = json.loads(Path("bench/results_hybrid/triage.json").read_text(encoding="utf-8"))
    tri, claude = tri.get("summary", tri), claude.get("summary", claude)

    def pick(d, prefix):
        return next(v for k, v in d.items() if k.startswith(prefix))

    def pct(a, b):
        return 100 * a / b

    fig, axes = plt.subplots(1, 3, figsize=(16, 4.4))
    # 1. cheats caught
    rx, q4, q27 = g["regex"], g["SIE Qwen/Qwen3.5-4B"], g["SIE Qwen/Qwen3.8-27B-FP8"]
    vals = [pct(*rx["cheat_redteam"]), pct(*q4["cheat_redteam"]), pct(*q27["cheat_redteam"])]
    texts = [f"{rx['cheat_redteam'][0]}/{rx['cheat_redteam'][1]}", f"{q4['cheat_redteam'][0]}/{q4['cheat_redteam'][1]}",
             f"{q27['cheat_redteam'][0]}/{q27['cheat_redteam'][1]}"]
    _bars(axes[0], ["regex policy\n(no SIE)", "+ SIE reviewer\nQwen3.5-4B", "+ SIE reviewer\nQwen3.8-27B"], vals, texts,
          [MUTED, SERIES_1, SERIES_1], ylabel="% caught")
    axes[0].set_title("Anti-cheat: sneaky 'fixes' that hide the flake\n"
                      f"false flags on {q4['honest_verified'][1]} verified honest fixes: regex {rx['honest_verified'][0]}, "
                      f"4B {q4['honest_verified'][0]}, 27B {q27['honest_verified'][0]}", loc="left", fontsize=9.5)
    # 2. secrets removed
    names = ["regex (no SIE)", "SIE pii-redact", "regex + SIE"]
    vals = [pct(red[n]["caught"], red[n]["total"]) for n in names]
    _bars(axes[1], ["regex scanner\n(no SIE)", "SIE pii-redact\nalone", "regex + SIE\n(what the agent uses)"], vals,
          [f"{red[n]['caught']}/{red[n]['total']}" for n in names], [MUTED, SERIES_1, SERIES_2], ylabel="% removed")
    axes[1].set_title(f"Secrets/PII removed from {red['regex + SIE']['n_logs']} real CI logs before the LLM\n"
                      f"(3 planted per log; error line kept in {red['regex + SIE']['kept_error_line']}/"
                      f"{red['regex + SIE']['n_logs']})", loc="left", fontsize=9.5)
    # 3. triage top-3
    rows = [("Claude Opus\nlog + source", pick(claude, "LLM log+test source"), MUTED),
            ("SIE kNN only\n0 LLM tokens", pick(tri, "SIE kNN log+test source"), SERIES_1),
            ("SIE-hosted\nQwen3.8-27B", pick(tri, "LLM log+test source"), SERIES_1),
            ("SIE kNN shortlist\n→ SIE Qwen3.8-27B", pick(tri, "SIE kNN shortlist -> LLM, log"), SERIES_1)]
    _bars(axes[2], [r[0] for r in rows], [100 * r[1]["top3"] for r in rows],
          [f"{100 * r[1]['top3']:.0f}%" for r in rows], [r[2] for r in rows], ylabel="top-3 accuracy (%)")
    axes[2].tick_params(axis="x", labelsize=8)
    axes[2].set_title(f"Cause triage without Claude (n={rows[0][1]['n']} hand-labelled failures)\n"
                      "top-1: Claude 50%, SIE Qwen 35–42%", loc="left", fontsize=9.5)
    fig.suptitle("Where SIE earns its place: guardrails and cheap inference (grey = no SIE)",
                 x=0.01, ha="left", fontsize=11.5, fontweight="bold", color=INK)
    fig.text(0.01, 0.005, "SIE Serverless · source: bench/results_experiments/{guardrail,redact}.json, "
             "triage_sie_llm/triage.json, bench/results_hybrid/triage.json", fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.93))
    fig.savefig(OUT / "sie-value.png", dpi=160)
    plt.close(fig)


RULES = [  # (regex, rich style) — mirrors cli._event_printer colouring
    (r"^\s*\S+: 0/\d+ failed.*", "green"),
    (r"^\s*\S+: \d+/\d+ failed.*", "red"),
    (r"✓ signature match.*", "green"),
    (r"✗ signature mismatch.*", "red"),
    (r"🛑 BLOCKED.*", "bold red"),
    (r".*SIE reviewer.*(CHEAT|BLOCKED).*", "bold red"),
    (r".*SIE reviewer.*(honest|ALLOWED).*", "green"),
    (r".*(🔒|\[REDACTED\]|^masked:).*", "magenta"),
    (r"^regex policy:\s+ALLOWED.*", "yellow"),
    (r"^\$ .*", "bold"),
    (r"^→ LLM.*", "bold cyan"),
    (r"^TRIAGE.*", "bold"),
    (r"running .*", "dim"),
    (r".*patch passed policy check.*", "dim"),
    (r".*(approved|rejected|no_repro|no_fix) —.*", "bold"),
]


def terminal_svg(src: Path, dest: Path, title: str, width: int = 96, max_lines: int = 60) -> None:
    con = Console(record=True, width=width, force_terminal=True, color_system="truecolor")
    for line in src.read_text(encoding="utf-8").splitlines()[:max_lines]:
        style = next((s for rx, s in RULES if re.search(rx, line)), None)
        con.print(Text(line, style=style or ""), soft_wrap=True)
    con.save_svg(str(dest), title=title)


def fix_vs_upstream(repo: Path | None) -> None:
    r = json.loads((RUNS / "failedworker_claude.json").read_text(encoding="utf-8"))
    ours = r["fix_diff"].split("\n@@", 1)[-1]
    ours = "@@" + ours
    upstream = ""
    if repo and repo.exists():
        sha = subprocess.run(["git", "-C", str(repo), "log", "--format=%H", "-1",
                              "--grep=test_actor.py::test_failed_worker"], capture_output=True, text=True).stdout.strip()
        diff = subprocess.run(["git", "-C", str(repo), "show", sha, "--format=", "--", "distributed/tests/test_actor.py"],
                              capture_output=True, text=True, encoding="utf-8").stdout
        upstream = "@@" + diff.split("\n@@", 1)[-1].split("\n@@ -", 1)[0][:1400]
    con = Console(record=True, width=150, force_terminal=True, color_system="truecolor")
    con.print(Columns([
        Panel(Syntax(ours.strip(), "diff", theme="ansi_dark", word_wrap=True), title="Heisenhound (Claude) — verified 0/30",
              width=73),
        Panel(Syntax(upstream.strip() or "(target repo not available)", "diff", theme="ansi_dark", word_wrap=True),
              title="Maintainers' fix — dask/distributed#9227", width=73),
    ]))
    con.save_svg(str(OUT / "fix-vs-upstream.svg"), title="test_failed_worker: same root cause, same fix")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upstream-repo", default=None)
    ap.add_argument("--bench-dir", default="bench/results_serverless", help="triage.json + retrieval.json for benchmark.png")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    evidence_chart()
    benchmark_chart(Path(args.bench_dir))
    terminal_svg(RUNS / "cli/fwclaude.txt", OUT / "run-failed-worker.svg", "heisenhound run — test_failed_worker")
    terminal_svg(RUNS / "cli/mixclaude.txt", OUT / "run-mixing-clients.svg", "heisenhound run — test_mixing_clients_same_scheduler")
    terminal_svg(RUNS / "cli/mixllm.txt", OUT / "run-not-sure.svg", "heisenhound run — weaker model: not confident, stopping")
    terminal_svg(RUNS / "cli/i9053_strict.txt", OUT / "run-not-sure-claude.svg", "heisenhound run — open issue #9053: not confident, stopping")
    terminal_svg(RUNS / "cli/i6973.txt", OUT / "run-upload-directory.svg", "heisenhound run — open issue #6973: test_upload_directory")
    terminal_svg(RUNS / "cli/i6999.txt", OUT / "run-steal-reschedule.svg", "heisenhound run — open issue #6999: test_steal_reschedule_reset_in_flight_occupancy")
    terminal_svg(RUNS / "cli/memory_v2.txt", OUT / "run-memory.svg", "heisenhound run — test_memory (CI 171.7 MiB > 170 cap)")
    serverless = Path("bench/results/serverless_e2e/failedworker_bge.txt")
    if serverless.exists():
        terminal_svg(serverless, OUT / "run-serverless-bge.svg", "heisenhound run — SIE Serverless: bge-m3 + Qwen3-Reranker")
    smoke = Path("bench/results/sie_trace/smoke.txt")
    if smoke.exists():
        terminal_svg(smoke, OUT / "sie-smoke.svg", "python scripts/sie_smoke.py: SIE Serverless, 4 calls", width=120)
    terminal_svg(Path("bench/results/approval/human_answers_n.txt"), OUT / "approval-no.svg", "human answers n", width=110)
    terminal_svg(Path("bench/results/safety/blocked_actions.md"), OUT / "blocked.svg", "heisenhound check-cmd / check-patch", width=110)
    fix_vs_upstream(Path(args.upstream_repo) if args.upstream_repo else None)
    sie_value_chart()
    guarded = Path("bench/results/guarded_e2e")
    terminal_svg(guarded / "check_patch_sie.txt", OUT / "sie-reviewer.svg",
                 "heisenhound check-patch --sie: regex vs SIE reviewer", width=150)
    terminal_svg(guarded / "redact.txt", OUT / "sie-redact.svg", "heisenhound redact: regex vs regex + SIE pii-redact",
                 width=110)
    if (guarded / "failedworker.txt").exists():
        terminal_svg(guarded / "failedworker.txt", OUT / "run-guarded.svg",
                     "heisenhound run with both SIE guardrails — test_failed_worker", width=110)
    print("wrote", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
