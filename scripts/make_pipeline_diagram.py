"""Draw docs/img/pipeline.png: the Heisenhound pipeline as one picture (replaces the README mermaid chart).

    python scripts/make_pipeline_diagram.py
"""
from __future__ import annotations

import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

OUT = Path(__file__).resolve().parent.parent / "docs" / "img" / "pipeline.png"

NAVY, BLUE, ORANGE, GREEN = "#141E33", "#2979D8", "#EB6A36", "#1E8E4E"
LIGHT, RED_BG, RED = "#F3F4F7", "#FBE9E6", "#C0392B"

STAGES = [
    ("1  TRIAGE", BLUE, "Read the CI log. Pull out the test name, error and file. Guess the cause. "
     "Find 3 similar past fixes in git history. Hide secrets before any AI sees the log.", "SIE", None),
    ("2  CONFIRM", BLUE, "Run the test 30 times on this machine to check it really is flaky.",
     "test runner  (pytest x30)", "Fails 30/30  =>  not_flaky.  Stop."),
    ("3  REPRODUCE", ORANGE, "Claude writes a small patch that forces the failure. Keep it only if the test "
     "fails 90%+ of runs with the same error on the same line as CI.",
     "Claude  +  test runner  +  SIE", "Cheat, wrong error or too few failures:  "
     "rewrite (max 4 tries).  Out of tries  =>  no_repro."),
    ("4  FIX", ORANGE, "Claude writes the fix. It must pass 30/30 with the reproducer still applied, "
     "then 30/30 with the reproducer removed.",
     "Claude  +  SIE reviewer  +  test runner", "Cheat or still failing:  rewrite (max 4 tries).  "
     "Out of tries  =>  no_fix."),
    ("5  APPROVE", GREEN, "Show the numbers and the diff. A human types y or n. Default is No.",
     "human", "n  =>  revert everything.  Repo is left untouched."),
    ("6  COMMIT", GREEN, "Commit the fix only (not the reproducer) on a heisenhound/* branch. "
     "Write report.md, report.json and the action log. Never pushes, never opens a PR.", "git", None),
]


def main() -> None:
    fig, ax = plt.subplots(figsize=(16, 7.4), dpi=200)
    ax.set_xlim(0, 160)
    ax.set_ylim(0, 74)
    ax.axis("off")
    fig.patch.set_facecolor("white")

    ax.text(2, 71.5, "Heisenhound pipeline: from a failed CI log to a verified fix",
            fontsize=17, fontweight="bold", color=NAVY, va="center")

    w, gap, x0 = 23.5, 2.8, 2
    for i, (title, color, body, who, exit_txt) in enumerate(STAGES):
        x = x0 + i * (w + gap)
        ax.add_patch(FancyBboxPatch((x, 51), w, 7, boxstyle="round,pad=0,rounding_size=1.2", fc=color, ec="none"))
        ax.text(x + w / 2, 54.5, title, color="white", fontsize=13, fontweight="bold", ha="center", va="center")
        ax.add_patch(FancyBboxPatch((x, 28), w, 23.2, boxstyle="round,pad=0,rounding_size=1.2", fc=LIGHT, ec="none"))
        ax.text(x + 1.2, 49.6, textwrap.fill(body, 26), fontsize=9.6, color="#222", va="top", linespacing=1.35)
        # who does the work
        ax.add_patch(FancyBboxPatch((x, 22), w, 4.8, boxstyle="round,pad=0,rounding_size=1", fc="white", ec=color, lw=1.4))
        ax.text(x + w / 2, 24.4, textwrap.fill(who, 24), fontsize=8.8, color=color, fontweight="bold",
                ha="center", va="center", linespacing=1.2)
        if i < len(STAGES) - 1:
            ax.add_patch(FancyArrowPatch((x + w + 0.2, 54.5), (x + w + gap - 0.2, 54.5), arrowstyle="-|>",
                                         mutation_scale=16, color=NAVY, lw=2))
        if exit_txt:
            ax.add_patch(FancyArrowPatch((x + w / 2, 21.6), (x + w / 2, 17.4), arrowstyle="-|>",
                                         mutation_scale=13, color=RED, lw=1.6))
            ax.add_patch(FancyBboxPatch((x, 4.5), w, 12.8, boxstyle="round,pad=0,rounding_size=1.2",
                                        fc=RED_BG, ec=RED, lw=1.2))
            ax.text(x + 1.2, 16.2, textwrap.fill(exit_txt, 26), fontsize=9.2, color="#7a1f15", va="top",
                    linespacing=1.35)

    # input arrow into stage 1
    ax.text(x0, 66.5, "INPUT:  failed CI log  +  the repo", fontsize=11, fontweight="bold",
            color=NAVY, ha="left", va="center")
    ax.add_patch(FancyArrowPatch((x0 + w / 2, 65), (x0 + w / 2, 58.6), arrowstyle="-|>",
                                 mutation_scale=16, color=NAVY, lw=2))

    ax.text(2, 1.4, "Rule behind every step: the agent never trusts the AI. Every decision comes from running "
            "the test and counting failures.      Red boxes = ways a run can stop early or loop back.",
            fontsize=9.5, color="#555", va="center")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, bbox_inches="tight", facecolor="white")
    print("wrote", OUT)


if __name__ == "__main__":
    main()

