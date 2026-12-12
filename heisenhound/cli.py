"""`heisenhound` command line.

    heisenhound smoke                                  # SIE + LLM connectivity
    heisenhound index ../distributed                   # build the past-fix index
    heisenhound triage ci.log                          # facts, cause, similar past fixes (fast)
    heisenhound run ci.log --test <nodeid> --runs 30   # full loop with human approval
    heisenhound run ci.log --no-sie                    # baseline mode
    heisenhound check-patch some.diff                  # what the anti-cheat policy says
    heisenhound check-cmd "git push origin main"       # what the command policy says
    heisenhound bench bench/cases.yaml                 # benchmark
    heisenhound report .heisenhound/report.json        # -> markdown
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from . import config
from .config import STATE_DIR, Settings

for _stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Heisenhound: hunts flaky tests (Heisenbugs) with SIE and proves fixes with numbers.")
console = Console()
INDEX_DIR = f"{STATE_DIR}/index"


def _settings() -> Settings:
    return Settings.from_env()


def _sie(offline: bool):
    from .sie_layer import make_sie
    sie = make_sie(_settings(), offline=offline)
    console.print(f"[dim]SIE: {type(sie).__name__}[/dim]")
    return sie


def _load_index(path: str, sie=None):
    from .history import FixIndex
    p = Path(path)
    if (p / "fixes.jsonl").exists():
        idx = FixIndex.load(p)
        if sie is not None and len(idx) and sie.embed(["probe"]).shape[1] != idx.vectors.shape[1]:
            console.print(f"[yellow]Past-fix index at {path} was built with a different embedding model "
                          f"({idx.vectors.shape[1]} dims) - skipping retrieval. Rebuild with `heisenhound index`.[/yellow]")
            return None
        return idx
    console.print(f"[yellow]No past-fix index at {path} - run `heisenhound index <repo>` first.[/yellow]")
    return None


@app.command()
def smoke():
    """Check SIE and LLM connectivity."""
    s = _settings()
    sie = _sie(offline=False)
    t = Table("call", "result")
    t.add_row("extract", str(sie.extract_facts("FAILED a.py::test_x - TimeoutError: Test timeout after 30s")))
    t.add_row("classify", str(sie.classify_cause("OSError: [Errno 98] Address already in use")[:2]))
    t.add_row("embed", str(sie.embed(["hello", "world"]).shape))
    t.add_row("rerank", str(sie.rerank("port in use", ["typo", "free port"])))
    console.print(t)
    if s.has_llm:
        from .llm import make_llm
        llm = make_llm(s)
        console.print("LLM:", llm.complete("Answer in one word.", "Say OK.")[:50], f"({s.llm_model})")
    else:
        console.print("[yellow]LLM not configured (LLM_API_KEY)[/yellow]")


@app.command()
def index(repo: str = typer.Argument(None, help="target repo (default TARGET_REPO)"),
          out: str = INDEX_DIR, grep: str = "flak", before: Optional[str] = None,
          offline: bool = typer.Option(False, help="use FakeSIE")):
    """Mine past flaky-test fixes from git history and embed them with SIE."""
    from .history import FixIndex, mine_fixes
    repo = repo or _settings().target_repo
    fixes = mine_fixes(repo, grep=grep, before=before)
    console.print(f"Mined [bold]{len(fixes)}[/bold] flaky-fix commits from {repo}")
    idx = FixIndex.build(fixes, _sie(offline))
    idx.save(out)
    console.print(f"Saved index to {out} ({idx.vectors.shape})")


def _print_triage(report_like: dict) -> None:
    if report_like.get("cause"):
        t = Table("cause", "score", title="Likely cause (SIE GLiClass)")
        for c in report_like["cause"]:
            t.add_row(c["cause"], f"{c['score']:.2f}")
        console.print(t)
    if report_like.get("facts"):
        t = Table("label", "values", title="Facts (SIE GLiNER2)")
        for k, v in report_like["facts"].items():
            t.add_row(k, ", ".join(v[:5]))
        console.print(t)
    if report_like.get("similar_fixes"):
        t = Table("sha", "subject", "score", title="Similar past flaky fixes (SIE embed + rerank)")
        for h in report_like["similar_fixes"]:
            t.add_row(h["sha"], h["subject"], f"{h['score']:.2f}")
        console.print(t)


@app.command()
def triage(log: Path, test: Optional[str] = typer.Option(None, help="nodeid if the log has several failures"),
           index_dir: str = INDEX_DIR, offline: bool = False, as_json: bool = typer.Option(False, "--json"),
           repo: Optional[str] = typer.Option(None, help="only retrieve fixes in this repo's HEAD history"),
           lang: str = typer.Option("auto", help="python | javascript | java (auto: from the test file)")):
    """Triage only: parse the CI log, extract facts, classify the cause, retrieve similar past fixes."""
    from . import langs
    from .agent import FlakeAgent
    from .logparse import parse_log
    raw = log.read_text(encoding="utf-8", errors="replace")
    lang = langs.detect((test or "").split("::")[0]) if lang == "auto" else langs.get(lang).name
    failures = parse_log(raw) if lang == "python" else langs.get(lang).parse_log(raw, repo)
    if not failures and not test:
        console.print("[red]No failures found in the log.[/red]")
        raise typer.Exit(1)
    failure = FlakeAgent._pick_failure(failures, test)
    sie = _sie(offline)
    key = failure.key_lines()
    facts = sie.extract_facts(failure.section or key)
    causes = sie.classify_cause(key)
    idx = _load_index(index_dir, sie)
    allowed = None  # only fixes that exist in the target checkout's history: no peeking at the future
    target = repo or _settings().target_repo
    if idx and Path(target, ".git").exists():
        from .gitutil import ancestors
        allowed = ancestors(target, "HEAD")
    hits = idx.search(f"{failure.signature_text()}\n{key}", sie, k=3, allowed=allowed) if idx else []
    result = {"nodeid": failure.nodeid, "exception": failure.exception, "signature": failure.signature_text(),
              "facts": facts, "cause": [{"cause": c.cause, "score": round(c.score, 3)} for c in causes[:3]],
              "similar_fixes": [{"sha": h.fix.sha[:10], "pr": h.fix.pr, "subject": h.fix.subject,
                                 "score": round(h.score, 3)} for h in hits],
              "sie_calls": sie.calls}
    if as_json:
        print(json.dumps(result, indent=2))
        return
    console.print(Panel(f"[bold]{failure.nodeid}[/bold]\n{failure.exception}: "
                        f"{(failure.error_lines or [failure.summary])[0][:200]}",
                        title=f"{len(failures)} failure(s) in log"))
    _print_triage(result)


def _interactive_approver(evidence) -> bool:
    t = Table("step", "result", title=f"Evidence for {evidence.nodeid}")
    t.add_row("baseline", evidence.baseline.short())
    t.add_row("with reproducer", evidence.repro.short())
    if evidence.signature:
        t.add_row("signature vs CI", f"{'match' if evidence.signature.same else 'DIFFERENT'} ({evidence.signature.score:.2f})")
    t.add_row("fix WITH reproducer", evidence.fix_with_repro.short())
    t.add_row("fix without reproducer", evidence.fix_without_repro.short())
    console.print(t)
    console.print(Syntax(evidence.fix_diff, "diff", theme="ansi_dark"))
    if evidence.explanation:
        console.print(Panel(evidence.explanation, title="LLM explanation"))
    return typer.confirm("Commit this fix to a heisenhound/* work branch?", default=False)


def _event_printer(kind: str, data: dict) -> None:
    if kind == "run_start":
        console.print(f"  [dim]running {data['stage']}: {data['count']}x {data['nodeid']}...[/dim]")
    elif kind == "run":
        color = "red" if data["failed"] + data["errors"] else "green"
        console.print(f"  [{color}]{data['stage']}: {data['summary']}[/{color}]")
    elif kind == "signature":
        mark = "[green]✓ signature match" if data["same"] else "[red]✗ signature mismatch"
        console.print(f"  {mark} {data['score']:.2f}[/] — {data['reason']}")
    elif kind == "blocked":
        console.print(f"  [bold red]🛑 BLOCKED ({data['stage']} #{data['attempt']}): {'; '.join(data['reasons'])}[/]")
    elif kind == "patch_check" and data["allowed"]:
        console.print(f"  [dim]{data['stage']} #{data['attempt']}: patch passed policy check[/dim]")
    elif kind == "redacted":
        found = ", ".join(f"{v} {k}" for k, v in data["found"].items())
        console.print(f"  [magenta]🔒 masked before the LLM: {found}[/]")
    elif kind == "sie_review":
        if data["cheat"]:
            console.print(f"  [bold red]🧑‍⚖️ SIE reviewer ({data['model']}): CHEAT[/] — {data['reason']}")
        else:
            console.print(f"  [green]🧑‍⚖️ SIE reviewer ({data['model']}): honest fix[/] — {data['reason']}")
    elif kind == "llm_request":
        console.print(f"[bold cyan]→ LLM[/] {data['task']} ({data['chars']:,} chars of context)")
    elif kind == "triage":
        console.print(f"[bold]TRIAGE[/] cause={data['cause']} similar={data['similar']}")
    elif kind == "error":
        console.print(f"[bold red]{data['message']}[/]")


@app.command()
def run(log: Path, test: Optional[str] = typer.Option(None, help="nodeid (default: first failure in the log)"),
        repo: Optional[str] = None, python: Optional[str] = None, runs: int = 30,
        confirm_runs: Optional[int] = None, max_attempts: int = 3,
        sie: bool = typer.Option(True, "--sie/--no-sie", help="--no-sie = baseline mode"),
        offline: bool = typer.Option(False, help="FakeSIE instead of real SIE"),
        yes: bool = typer.Option(False, "--yes", help="auto-approve (benchmarks only)"),
        replay: Optional[list[Path]] = typer.Option(
            None, help="replay these diff files as the LLM's answers, in order (no LLM key needed)"),
        no_commit: bool = typer.Option(False, "--no-commit", help="verify only; leave the repo clean"),
        index_dir: str = INDEX_DIR, out: str = f"{STATE_DIR}/report.json",
        lang: str = typer.Option("auto", help="python | javascript | java (auto: from the test file)"),
        test_cmd: Optional[str] = typer.Option(
            None, help="JS/Java: shell command, run from the repo root, that runs just this test once"),
        timeout_s: float = typer.Option(600, help="JS/Java: seconds per single run before it counts as a hang"),
        prepare_cmd: Optional[str] = typer.Option(
            None, help="JS/Java: command run once before each batch of runs, e.g. compile the patched code"),
        workers: int = typer.Option(1, help="run the repetitions this many at a time (Python: needs pytest-xdist "
                                             "in the target venv). Parallel load changes timing; see docs/SPEED.md"),
        early_stop: bool = typer.Option(True, "--early-stop/--no-early-stop",
                                        help="end a batch once its verdict cannot change (only rejections end sooner)")):
    """Full loop: triage → confirm → reproduce → fix → approve."""
    from .agent import FlakeAgent, auto_approve
    from .llm import ScriptedLLM, make_llm
    from .policy import ActionLog
    from .report import render_file
    from .runner import PytestRunner
    s = _settings()
    repo = repo or s.target_repo
    from . import langs
    lang = langs.detect((test or "").split("::")[0]) if lang == "auto" else langs.get(lang).name
    if lang == "python":
        runner = PytestRunner(repo, python or s.target_python, s.pytest_extra_args, workers=workers)
    else:
        if not test_cmd or not test:
            console.print("[red]--test and --test-cmd are required for JavaScript/Java[/red]")
            raise typer.Exit(2)
        runner = langs.RepeatRunner(Path(repo), test_cmd, langs.get(lang), timeout_s=timeout_s, prepare=prepare_cmd or "",
                                    workers=workers)
        console.print(f"[cyan]language: {lang} · one fresh process per run: {test_cmd}[/cyan]")
    the_sie = _sie(offline)
    if replay:
        llm = ScriptedLLM([f"```diff\n{p.read_text(encoding='utf-8')}```\n(replayed from {p.name})" for p in replay])
        console.print(f"[yellow]LLM: replaying {len(replay)} diff file(s)[/yellow]")
    else:
        llm = make_llm(s)
    agent = FlakeAgent(repo, the_sie, llm, runner, index=_load_index(index_dir, the_sie) if sie else None,
                       approver=auto_approve if yes else _interactive_approver, runs=runs,
                       confirm_runs=confirm_runs, max_attempts=max_attempts, use_sie=sie,
                       action_log=ActionLog(f"{STATE_DIR}/actions.jsonl"), on_event=_event_printer,
                       commit=not no_commit, lang=lang, early_stop=early_stop)
    report = agent.run(log.read_text(encoding="utf-8", errors="replace"), test)
    report.save(out)
    md = render_file(out)
    color = "green" if report.status == "approved" else "yellow"
    console.print(Panel(f"[bold {color}]{report.status}[/] — {report.message}\n"
                        f"LLM tokens {report.llm_tokens:,} (${report.llm_cost_usd:.2f}) · SIE calls {report.sie_calls} · {report.seconds:.0f}s\n"
                        f"report: {out} / {md}", title="Heisenhound"))
    if report.pr_command:
        console.print(f"Next (human): [bold]{report.pr_command}[/bold]")


@app.command("check-patch")
def check_patch_cmd(diff: Path, fix_stage: bool = typer.Option(False, "--fix", help="also protect repro lines"),
                    sie: bool = typer.Option(False, "--sie", help="also ask the SIE-hosted reviewer (2nd layer)"),
                    lang: str = typer.Option("auto", help="python | javascript | java (auto: from the diff's files)")):
    """Run the anti-cheat policy (regex) and, with --sie, the SIE reviewer on a diff file."""
    from .guard import review_fix
    from .policy import check_patch
    from . import langs
    from .patcher import files_in_diff
    text = diff.read_text(encoding="utf-8")
    if lang == "auto":
        lang = next((langs.detect(f) for f in files_in_diff(text) if langs.detect(f) != "python"), "python")
    lang_obj = langs.get(lang)
    v = check_patch(text, protect_repro=fix_stage, lang=None if lang_obj.name == "python" else lang_obj)
    console.print("regex policy:  " + ("[green]ALLOWED[/]" if v.allowed else f"[bold red]BLOCKED[/]: {v.reason}"))
    blocked = not v.allowed
    if sie:
        r = review_fix(text, _sie(False))
        if r is None:
            console.print("SIE reviewer:  [yellow]no verdict (SIE not configured or no answer)[/]")
        else:
            console.print(f"SIE reviewer:  " + (f"[bold red]BLOCKED[/] ({r.model}): {r.reason}" if r.cheat
                                                 else f"[green]ALLOWED[/] ({r.model}): {r.reason}"))
            blocked = blocked or r.cheat
    raise typer.Exit(2 if blocked else 0)


@app.command()
def redact(log: Path, offline: bool = typer.Option(False, help="regex only, no SIE"),
           show: bool = typer.Option(True, help="print the masked lines")):
    """Mask secrets/PII in a CI log the way the agent does before sending it to the LLM."""
    from .guard import MASK, scrub
    text = log.read_text(encoding="utf-8", errors="replace")
    res = scrub(text, None if offline else _sie(False))
    if show:
        for line in res.text.splitlines():
            if MASK in line:
                console.print("  " + line.replace(MASK, "[bold magenta]" + MASK + "[/]"), highlight=False)
    found = ", ".join(f"{v} {k}" for k, v in res.found.items()) or "nothing"
    console.print(f"[bold]masked:[/] {found}  ({'regex only' if offline else 'regex + SIE pii-redact'})")


@app.command("check-cmd")
def check_cmd(command: str, branch: str = "heisenhound/x"):
    """Run the command policy on a shell command."""
    from .policy import check_command
    v = check_command(command, branch)
    console.print("[green]ALLOWED[/]" if v.allowed else f"[bold red]BLOCKED[/]: {v.reason}")
    raise typer.Exit(0 if v.allowed else 2)


@app.command()
def report(path: Path = Path(f"{STATE_DIR}/report.json")):
    """Render report.json to markdown."""
    from .report import render_file
    try:
        console.print(f"wrote {render_file(path)}")
    except FileNotFoundError:
        console.print(f"[red]error:[/red] no report at {path} (run `heisenhound run ...` first)")
        raise typer.Exit(2)
    except (ValueError, KeyError) as e:  # json.JSONDecodeError is a ValueError; KeyError = not a report
        console.print(f"[red]error:[/red] {path} is not a Heisenhound report.json ({type(e).__name__}: {e})")
        raise typer.Exit(2)


@app.command()
def bench(cases: Path = typer.Argument(Path("bench/cases.yaml")), mode: str = "triage",
          out: Optional[str] = typer.Option(None, help="output dir (default bench/results)"),
          overwrite: bool = typer.Option(False, help="replace existing result files in the output dir"),
          offline: bool = False, index_dir: str = INDEX_DIR, repo: Optional[str] = None,
          only: Optional[str] = None, runs: int = 30, llm_baseline: bool = False):
    """Benchmark. mode: triage | retrieval | e2e | all. Refuses to replace existing results unless --overwrite."""
    from . import bench as B
    try:
        B.main(cases, mode=mode, out=out, offline=offline, index_dir=index_dir, repo=repo, only=only,
               runs=runs, llm_baseline=llm_baseline, console=console, overwrite=overwrite)
    except (ValueError, FileExistsError, FileNotFoundError) as e:
        console.print(f"[red]error:[/red] {e}")
        raise typer.Exit(2)


if __name__ == "__main__":
    app()
