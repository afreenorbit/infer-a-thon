"""Images for the multi-language results and the prompt-only comparison, from committed evidence only.

    python scripts/make_multilang_images.py

* multilang-adapters.png      what is shared and what each language adapter supplies (heisenhound/langs.py)
* multilang-evidence.png      runs failing per step for the 5 cases outside dask (bench/results/multilang/*.json)
* multilang-vs-upstream.svg   one table: cause, our fix, the maintainers' fix, verdict
* fix-vs-upstream-<case>.svg  our fix next to the maintainers' fix (bench/multilang/*/upstream_fix.diff)
* run-<case>.svg              the CLI's real output for each run (bench/results/multilang/cli/*.txt)
* prompt-only-vs-heisenhound.png  Claude + dask's skill vs Heisenhound, judged by code (bench/results/prompt_only/)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_readme_images as base  # noqa: E402  (palette, bar helper, terminal colouring rules)
from make_readme_images import GRID, INK, INK_2, MUTED, OUT, SERIES_1, SERIES_2, SURFACE, plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402
from rich import box  # noqa: E402
from rich.columns import Columns  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.syntax import Syntax  # noqa: E402
from rich.table import Table  # noqa: E402
from rich.text import Text  # noqa: E402

ML = Path("bench/results/multilang")
INPUTS = Path("bench/multilang")
PO = Path("bench/results/prompt_only")

# key, report json, input dir, panel title, upstream label, hunk keywords for the upstream diff
CASES = [
    ("filelock", "filelock_claude.json", "py2", "Python · tox-dev/filelock\ntest_strict_soft_reaper_…", "#809",
     None),
    ("pino", "pino_claude.json", "js", "JavaScript · pinojs/pino\ntransport uses pino config …", "#2434",
     ["without customizations"]),
    ("express_session", "express_session_claude.json", "js2", "JavaScript · expressjs/session\n.originalMaxAge …",
     "5d5b51f", None),
    ("stopwatch", "stopwatch_claude.json", "java", "Java · apache/commons-lang\nStopWatchTest#testSuspend", "ed8caf9",
     ["testSuspend"]),
    ("emptyprops", "emptyprops_claude.json", "java2",
     "Java · apache/commons-collections\nEmptyPropertiesTest#testStoreTo…", "f1e2c87",
     ["public void testStoreToOutputStream"]),
]



def _unmangle(line: str) -> str:
    """Some captures were UTF-8 bytes decoded as cp437 or cp1252 by the console; undo that line by line."""
    for enc in ("cp437", "cp1252"):
        if any(m in line for m in ("Γ", "┬", "≡ƒ", "Â", "â€")):
            try:
                line = line.encode(enc).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    return line


def _report(name: str) -> dict:
    return json.loads((ML / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- adapters diagram
def adapters_diagram() -> None:
    fig, ax = plt.subplots(figsize=(14, 4.9))
    ax.set_xlim(0, 14)
    ax.set_ylim(0.7, 5.6)
    ax.axis("off")

    def box_(x, y, w, h, text, fc, ec, fs=9.5, bold=False, color=INK):
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.12", fc=fc, ec=ec, lw=1.4))
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fs, color=color,
                fontweight="bold" if bold else "normal", linespacing=1.35)

    ax.text(0.2, 5.25, "One pipeline, one adapter per language", fontsize=13, fontweight="bold", color=INK)
    ax.text(0.2, 4.9, "Everything that decides (running the test, matching CI, the safety rules, the human gate) is "
            "shared. An adapter only says how to talk to one test framework.", fontsize=9.5, color=INK_2)
    stages = ["TRIAGE\nparse log · SIE facts,\ncause, past fixes", "CONFIRM\nrun the test N×",
              "REPRODUCE\nLLM patch → rules →\nrun N× → same as CI?", "FIX\nrules → SIE reviewer →\nN× with + N× without",
              "APPROVE\nhuman y/N →\nbranch commit"]
    for i, s in enumerate(stages):
        box_(0.2 + i * 2.75, 3.25, 2.45, 1.25, s, "#eaf2fc", SERIES_1, fs=9)
        if i:
            ax.annotate("", xy=(0.2 + i * 2.75, 3.87), xytext=(0.2 + i * 2.75 - 0.3, 3.87),
                        arrowprops=dict(arrowstyle="-|>", color=INK_2, lw=1.2))
    ax.text(0.2, 2.85, "shared core: agent.py · signature.py · policy.py · guard.py (SIE) · patcher.py · runner.py",
            fontsize=9, color=MUTED)
    langs = [
        ("Python", "pytest + pytest-repeat (unchanged)\ntracebacks: file.py:line\nno skip / xfail / flaky / reruns"),
        ("JavaScript / TypeScript", "mocha · jest · vitest · node:test\nfresh process per run\n"
                                    "no .skip / .only / retries"),
        ("Java", "Maven surefire · JUnit console launcher\nfresh JVM per run, compile once per batch\n"
                 "no @Disabled / @Ignore / assume / retries"),
    ]
    for i, (name, body) in enumerate(langs):
        x = 0.2 + i * 4.6
        box_(x, 0.95, 4.3, 1.5, "", SURFACE, SERIES_2)
        ax.text(x + 0.2, 2.1, name, fontsize=11, fontweight="bold", color=SERIES_2)
        ax.text(x + 0.2, 1.75, body, fontsize=9, color=INK, va="top", linespacing=1.5)
    ax.text(13.8, 0.75, "adapter = run one test N times · read a failure from a log · cheat rules · code shown to the "
            "LLM · prompt wording  (heisenhound/langs.py)", fontsize=8, color=MUTED, ha="right")
    fig.savefig(OUT / "multilang-adapters.png", dpi=160, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------- evidence chart
def evidence_chart() -> None:
    steps = [("baseline", "as-is"), ("repro", "with\nreproducer"), ("fix_with_repro", "fix +\nreproducer"),
             ("fix_without_repro", "fix\nalone")]
    fig, axes = plt.subplots(1, len(CASES), figsize=(19, 4.1), sharey=True)
    for ax, (key, fname, _, title, upstream, _) in zip(axes, CASES):
        r = _report(fname)
        vals, texts = zip(*[base._rate(r.get(k)) for k, _ in steps])
        texts = list(texts)
        if r["status"] == "no_fix":
            texts[2] = texts[3] = "blocked"
        colors = [SERIES_2 if k == "repro" else SERIES_1 for k, _ in steps]
        base._bars(ax, [l for _, l in steps], vals, texts, colors, ylabel="% of runs failing" if ax is axes[0] else "")
        sig = (r.get("signature") or {}).get("score")
        sub = f"\nmatch vs CI {sig:.2f}" if sig is not None else "\nmatch vs CI: not checked"
        status = "no_fix: every fix blocked" if r["status"] == "no_fix" else "fixed + verified"
        ax.set_title(f"{title}\nupstream {upstream} · {status} · ${r['llm_cost_usd']:.2f}{sub}", fontsize=8.6,
                     loc="left", color=INK)
    fig.suptitle("5 real flaky tests outside dask, in 3 languages: forced to fail every time, then fixed and re-run",
                 x=0.01, ha="left", fontsize=11.5, fontweight="bold", color=INK)
    fig.text(0.01, 0.005, "Claude Opus 5.5 + SIE Serverless · 20–30 runs per step · source: "
             "bench/results/multilang/*.json", fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 0.97))
    fig.savefig(OUT / "multilang-evidence.png", dpi=160)
    plt.close(fig)


# ---------------------------------------------------------------- comparison table
def vs_upstream_table() -> None:
    rows = [  # cause / ours / upstream / verdict, written from the diffs in bench/multilang and the reports
        ("filelock", "Python", "times one call, needs < 0.1 s; a busy machine is slower",
         "4 tries, all blocked; #1 stubbed time.sleep and silenced the reproducer",
         "replaced the timing check with 'sleep was never called'", "no_fix · guardrails also block upstream",
         "yellow"),
        ("pino", "JavaScript", "reads the log file after the 1st of 2 records",
         "also wait for the 2nd record, then re-read", "replaced the wait in 3 tests", "same cause, same idea", "green"),
        ("express_session", "JavaScript", "1 ms clock tick between set and read: 1999 ≠ 2000",
         "library stores the requested maxAge", "test accepts 1999 or 2000", "same cause, stricter fix", "green"),
        ("stopwatch", "Java", "test's time window did not enclose the watch's",
         "restart watch after start time; end time after suspend()", "same reordering + drops a 2 s ceiling",
         "same cause, same core idea", "green"),
        ("emptyprops", "Java", "store() writes the current second; 2 saves straddle a second",
         "compare without the timestamp line", "same, in this + 3 sibling tests", "same cause, same fix", "green"),
    ]
    t = Table(box=box.SIMPLE_HEAVY, show_lines=True, header_style="bold", expand=False)
    for col, w in [("case", 18), ("why it flaked", 30), ("Heisenhound (verified by runs)", 34),
                   ("maintainers' fix", 30), ("verdict", 24)]:
        t.add_column(col, width=w)
    for key, lang, cause, ours, up, verdict, style in rows:
        r = _report(next(c[1] for c in CASES if c[0] == key))
        stats = f"repro {base._rate(r['repro'])[1]}"
        if r.get("fix_without_repro"):
            stats += f", fix {base._rate(r['fix_with_repro'])[1]} + {base._rate(r['fix_without_repro'])[1]}"
        t.add_row(Text(f"{key}\n{lang}", style="bold"), cause, f"{ours}\n[dim]{stats}[/dim]", up,
                  Text(verdict, style=f"bold {style}"))
    con = Console(record=True, width=150, force_terminal=True, color_system="truecolor")
    con.print(t)
    con.save_svg(str(OUT / "multilang-vs-upstream.svg"), title="Heisenhound vs the maintainers' fixes")


# ---------------------------------------------------------------- side-by-side diffs
def _hunks(diff: str, keywords: list[str] | None, max_lines: int) -> str:
    out, cur = [], []
    for line in diff.splitlines():
        if line.startswith(("diff --git", "index ", "--- ", "+++ ", "commit ", "Author:", "Date:")) or (
                not cur and not line.startswith("@@")):
            continue
        if line.startswith("@@"):
            if cur:
                out.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        out.append(cur)
    if keywords:
        out = [h for h in out if any(k in "\n".join(h) for k in keywords)]
    lines = [l for h in out for l in h]
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"… ({len(lines) - max_lines} more lines)"]
    return "\n".join(lines)


def fix_vs_upstream(key: str, fname: str, inp: str, upstream: str, keywords: list[str] | None) -> None:
    r = _report(fname)
    if r["status"] == "no_fix":
        ours = (INPUTS / inp / "claude_fix1_blocked.diff").read_text(encoding="utf-8")
        up = (INPUTS / inp / "upstream_fix_this_test.diff").read_text(encoding="utf-8")
        left, right = "Claude fix #1: BLOCKED (mocked the reproducer's sleep)", \
            f"Maintainers' fix {upstream}: our guardrails block it too"
    else:
        ours, up = r["fix_diff"], (INPUTS / inp / "upstream_fix.diff").read_text(encoding="utf-8")
        f = r["fix_without_repro"]
        left, right = f"Heisenhound (Claude): 0/{f['count']} with and without the reproducer", \
            f"Maintainers' fix {upstream}" + (" (hunks for this test)" if keywords else "")
    ours, up = _hunks(ours, None, 40), _hunks(up, keywords, 40)
    con = Console(record=True, width=170, force_terminal=True, color_system="truecolor")
    con.print(Columns([
        Panel(Syntax(ours, "diff", theme="ansi_dark", word_wrap=True), title=left, width=83),
        Panel(Syntax(up, "diff", theme="ansi_dark", word_wrap=True), title=right, width=83),
    ]))
    con.save_svg(str(OUT / f"fix-vs-upstream-{key.replace('_', '-')}.svg"), title=f"{key}: our fix vs upstream")


# ---------------------------------------------------------------- run screenshots
def run_svg(key: str, title: str) -> None:
    raw = (ML / "cli" / f"{key}_claude.txt").read_text(encoding="utf-8-sig")
    lines = [_unmangle(l) for l in raw.splitlines()]
    start = next((i for i, l in enumerate(lines) if l.startswith("SIE:")), 0)
    if start:  # the long run command (local classpath) -> one short line; the full text stays in the .txt file
        head = " ".join(lines[:start])
        lang = re.match(r"language: (\S+)", head)
        if "java -jar" in head:
            method = re.search(r"--select-method\s*'?([^'\s]+)", "".join(lines[:start]))
            cmd = ("java -jar junit-platform-console-standalone.jar execute -cp <classpath> --select-method "
                   + (method.group(1) if method else "…"))
        else:
            cmd = head.split("per run: ", 1)[-1]
        lines = [f"language: {lang.group(1) if lang else '?'} · one fresh process per run:", f"  {cmd}"] + lines[start:]
    tmp = OUT / f".{key}.txt"
    tmp.write_text("\n".join(lines), encoding="utf-8")
    try:
        base.terminal_svg(tmp, OUT / f"run-{key.replace('_', '-')}.svg", title, width=110, max_lines=80)
    finally:
        tmp.unlink()


# ---------------------------------------------------------------- prompt-only comparison
def prompt_only_chart() -> None:
    j = lambda n: json.loads((PO / n).read_text(encoding="utf-8"))  # noqa: E731
    po, hh = j("judge_prompt_only_fix.json"), j("judge_heisenhound_fix.json")
    pu, hu = j("upstream_test_prompt_only_fix.json"), j("upstream_test_heisenhound_fix.json")
    checks = [("fix alone", po["fix_alone"], hh["fix_alone"]),
              ("fix with the 'worker lost'\nmessage forced 3 s late", po["fix_plus_repro"], hh["fix_plus_repro"]),
              ("maintainers' own race test\n(test_failed_worker_before_\nfuture_update)", pu, hu)]
    fig, ax = plt.subplots(figsize=(11, 4.4))
    w = 0.36
    for i, (label, a, b) in enumerate(checks):
        for dx, d, color in ((-w / 2, a, MUTED), (w / 2, b, SERIES_1)):
            v = 100 * d["failed"] / d["ran"]
            ax.bar(i + dx, v, width=w, color=color, edgecolor=SURFACE, linewidth=2, zorder=3)
            ax.text(i + dx, v + 2.5, f"{d['failed']}/{d['ran']}", ha="center", fontsize=10, fontweight="bold",
                    color=INK)
    ax.set_xticks(range(len(checks)), [c[0] for c in checks], fontsize=9)
    ax.set_ylim(0, 118)
    ax.set_ylabel("% of 30 runs failing")
    ax.yaxis.grid(True, color=GRID, linewidth=0.8, zorder=0)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(axis="y", length=0)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=MUTED, label="Claude + dask's flaky-test skill (prompt only); it said 'fixed' after "
                                                 "3,750 green runs"),
                       Patch(color=SERIES_1, label="Heisenhound (same model)")],
              frameon=False, loc="upper left", fontsize=8.8)
    ax.set_title("test_failed_worker: both fixes pass on their own; only one survives the race being forced",
                 loc="left", fontsize=11, fontweight="bold", color=INK)
    fig.text(0.01, 0.01, "Claude Opus 5.5 · one case, one run per side · source: bench/results/prompt_only/*.json",
             fontsize=8, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(OUT / "prompt-only-vs-heisenhound.png", dpi=160)
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    adapters_diagram()
    evidence_chart()
    vs_upstream_table()
    for key, fname, inp, title, upstream, kw in CASES:
        fix_vs_upstream(key, fname, inp, upstream, kw)
        run_svg(key, "heisenhound run — " + title.replace("\n", " — "))
    prompt_only_chart()
    print("wrote multilang images to", OUT)


if __name__ == "__main__":
    main()
