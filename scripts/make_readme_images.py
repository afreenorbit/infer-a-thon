"""Regenerate every image in docs/img/ from committed evidence (no hand-made pictures).

    python scripts/make_readme_images.py [--upstream-repo ../distributed]

* evidence.png      run counts per step for the three real cases (bench/results/runs/*.json)
* benchmark.png     retrieval Hit@3 and cause-classification accuracy (bench/results/*.json)
* run-*.svg         the CLI's real output for a run (bench/results/runs/cli/*.txt), re-coloured
                    with the same rules the CLI uses live
* approval.svg      the human y/N gate (bench/results/approval/*.txt)
* blocked.svg       the command policy table (bench/results/safety/blocked_actions.md)
* fix-vs-upstream.svg  Heisenhound's fix next to the maintainers' fix (needs the target repo)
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


RULES = [  # (regex, rich style) — mirrors cli._event_printer colouring
    (r"^\s*\S+: 0/\d+ failed.*", "green"),
    (r"^\s*\S+: \d+/\d+ failed.*", "red"),
    (r"✓ signature match.*", "green"),
    (r"✗ signature mismatch.*", "red"),
    (r"🛑 BLOCKED.*", "bold red"),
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
    print("wrote", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
