"""Draw docs/img/simple-story.png: the whole idea as 4 rows of 30 test runs (red = failed, green = passed).

    python scripts/make_simple_story.py

Numbers are the real test_failed_worker run (bench/results/runs/failedworker_claude.json).
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle

OUT = Path(__file__).resolve().parent.parent / "docs" / "img" / "simple-story.png"
NAVY, RED, GREEN = "#141E33", "#D8433B", "#2BA05A"

ROWS = [
    ("1. SEE IT FAIL", "Run the test 30 times as it is.", 4, "4 of 30 fail. Flaky, and hard to study."),
    ("2. FORCE IT TO FAIL", "Add a tiny delay (the reproducer) that triggers the bug.", 30,
     "30 of 30 fail, with the same error as CI. Now we can study it."),
    ("3. FIX IT", "Keep the delay on, add the fix, run 30 times.", 0,
     "0 of 30 fail, even with the bug being forced. The fix is real."),
    ("4. CHECK WITHOUT THE DELAY", "Take the delay off, run 30 times again.", 0,
     "0 of 30 fail. A human says yes, and only the fix is saved."),
]


def main() -> None:
    fig, ax = plt.subplots(figsize=(14, 6.4), dpi=200)
    ax.set_xlim(0, 140)
    ax.set_ylim(0, 64)
    ax.axis("off")
    ax.text(1, 61, "The whole idea: make the failure happen on demand, then prove the fix beats it",
            fontsize=16, fontweight="bold", color=NAVY, va="center")
    ax.text(1, 57, "Each dot is one run of the test.   red = failed   green = passed   (counts are real, from test_failed_worker; where the 4 reds sit in row 1 is illustrative)",
            fontsize=10.5, color="#555", va="center")
    for r, (title, sub, fails, result) in enumerate(ROWS):
        y = 48 - r * 13.5
        ax.text(1, y + 3.2, title, fontsize=13, fontweight="bold", color=NAVY, va="center")
        ax.text(1, y - 1.4, sub, fontsize=10, color="#444", va="center")
        for i in range(30):
            failed = i < fails if r != 0 else i in (3, 11, 19, 26)  # spread the 4 failures for realism
            ax.add_patch(Circle((62 + i * 2.55, y + 0.8), 0.95, fc=RED if failed else GREEN, ec="none"))
        ax.text(62, y - 3.0, result, fontsize=10.5, color=RED if fails else GREEN, fontweight="bold", va="center")
    fig.savefig(OUT, bbox_inches="tight", facecolor="white")
    print("wrote", OUT)


if __name__ == "__main__":
    main()

