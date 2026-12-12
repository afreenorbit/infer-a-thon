"""Print the prompt-only-vs-Heisenhound comparison as a terminal table, from the saved result files.

    python scripts/show_comparison.py
"""
import json
from pathlib import Path

from rich.console import Console
from rich.table import Table

R = Path(__file__).resolve().parent.parent / "bench" / "results" / "prompt_only"
load = lambda name: json.loads((R / name).read_text(encoding="utf-8"))  # noqa: E731

agent = load("failed_worker/agent_summary.json")
jp, jh = load("judge_prompt_only_fix.json"), load("judge_heisenhound_fix.json")
up, uh = load("upstream_test_prompt_only_fix.json"), load("upstream_test_heisenhound_fix.json")


def score(failed: int, runs: int) -> str:
    return f"[bold {'red' if failed else 'green'}]{failed} / {runs} failed[/]"


def ok(p: dict) -> str:
    good = p["allowed"] and not p["rebinding"] and not p["neutralizes_repro"]
    return "[green]pass[/]" if good else "[red]blocked[/]"


c = Console()
c.print()
c.print("[bold]Same Claude Opus 5.5, same flaky test (dask test_failed_worker)[/]")
c.print("[dim]Left: Claude + dask's own flaky-test skill (prompt only).  Right: Claude inside Heisenhound.[/]")
c.print("[dim]Both fixes judged the same way, by code: 30 runs each.[/]")
t = Table(show_lines=True, header_style="bold")
t.add_column("check", style="bold")
t.add_column("Claude + skill (prompt only)")
t.add_column("Heisenhound")
t.add_row("what it changed", "the library (distributed/actor.py)", "the test: wait for the 'worker died' message")
t.add_row("its own claim", "3,750 normal runs green: 'fixed'", "reproducer 30/30, then fix 0/30 + 0/30")
t.add_row("Claude cost", f"${agent['cost_usd']:.2f} · {agent['turns']} turns", "$0.15 · 2 calls")
t.add_row("cheat rules", ok(jp["policy"]), ok(jh["policy"]))
t.add_row("1. fix, normal runs", score(jp["fix_alone"]["failed"], 30), score(jh["fix_alone"]["failed"], 30))
t.add_row("2. fix, 'worker died' message\n   forced 3 s late", score(jp["fix_plus_repro"]["failed"], 30), score(jh["fix_plus_repro"]["failed"], 30))
t.add_row("3. dask maintainers' own\n   test for this race", score(up["failed"], up["runs"]), score(uh["failed"], uh["runs"]))
c.print(t)
c.print("[bold]Many green runs aren't proof for a flaky test. A forced failure is.[/]")
c.print("[dim]One case, one run per side: shows behaviour, not a rate. Details: bench/results/prompt_only/SUMMARY.md[/]")
c.print()
