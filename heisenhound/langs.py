"""Language adapters: the few places where Heisenhound depends on the test language.

Python (pytest) keeps the original code paths unchanged. JavaScript (mocha / jest / vitest / node:test) and
Java (Maven surefire / JUnit) add their own:

* how to run ONE test N times and count failures (`RepeatRunner`: a fresh process per run),
* how to read failures out of a CI log (exception type, message, stack frames, failing source line),
* which added/removed lines count as cheating (skip markers, retries, removed assertions),
* the source context the LLM gets, and the prompt wording.

The pipeline itself (triage, confirm, reproduce, fix, approve), the SIE calls and every acceptance rule are
shared: decisions are still made by running the test.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .logparse import ANSI_RE, Failure, clean_lines
from .runner import RunStats, StopRule, _run_with_tree_kill

TAG_TOKEN = "heisenhound-repro"


# ------------------------------------------------------------------------------------------
# Shared helpers
# ------------------------------------------------------------------------------------------

def read_line(repo: str | Path | None, path: str, line: int) -> str:
    """Whitespace-normalised source line `line` of `path` (resolved inside `repo`), or ''."""
    if not repo or line <= 0:
        return ""
    from .codectx import resolve_path
    rel = resolve_path(repo, path)
    if not rel:
        return ""
    try:
        lines = (Path(repo) / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return " ".join(lines[line - 1].split()) if line <= len(lines) else ""


def region(text: str, start: int, end: int) -> str:
    lines = text.splitlines()
    return "\n".join(lines[max(0, start - 1):min(len(lines), end)])


def block_end(lines: list[str], start_idx: int, max_lines: int = 120) -> int:
    """Index (0-based, inclusive) where a brace block that opens at/after `start_idx` closes."""
    depth, opened = 0, False
    for i in range(start_idx, min(len(lines), start_idx + max_lines)):
        code = re.sub(r"//.*$|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`", "", lines[i])
        for ch in code:
            if ch == "{":
                depth, opened = depth + 1, True
            elif ch == "}":
                depth -= 1
        if opened and depth <= 0:
            return i
    return min(len(lines), start_idx + max_lines) - 1


@dataclass
class RepeatRunner:
    """Runs one test N times, a fresh process each time (no framework has pytest-repeat's --count).

    `command` is a shell command run from the repo root that runs exactly the one test once. A run counts as
    failed when the command exits non-zero AND the adapter sees at least one executed test; a run that executed
    no test at all (wrong selector, compile error) counts as ran == 0, which the agent treats as an error."""
    repo: Path
    command: str
    lang: "Lang"
    timeout_s: float = 600
    env: dict[str, str] | None = None
    keep_failures: int = 3
    prepare: str = ""  # run once before each batch (e.g. compile the patched sources); a failure fails the batch
    workers: int = 1   # runs in parallel (one process each)
    history: list[RunStats] = field(default_factory=list)

    def _shell(self, command: str) -> list[str]:
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", command] if os.name == "nt" \
            else ["bash", "-lc", command]

    def run(self, nodeid: str, count: int, stop: "StopRule | None" = None) -> RunStats:
        stats = RunStats(nodeid=nodeid, count=count, planned=count, workers=max(1, self.workers))
        t0 = time.perf_counter()
        env = {**os.environ, "FORCE_COLOR": "0", "NO_COLOR": "1", "CI": "", **(self.env or {})}
        if self.prepare:
            out, timed_out = _run_with_tree_kill(self._shell(self.prepare + "; exit $LASTEXITCODE" if os.name == "nt"
                                                             else self.prepare), self.repo, env, self.timeout_s * 3)
            if timed_out or re.search(r"BUILD FAILURE|COMPILATION ERROR|\[ERROR\]", out):
                # The patch does not compile: nothing can run. ran == 0 makes the agent reject the attempt.
                stats.output_tail = "\n".join(clean_lines(out)[-80:])
                stats.seconds = time.perf_counter() - t0
                self.history.append(stats)
                return stats
        cmd = self._shell(self.command)
        last_out = ""
        done = 0

        def record(out: str, timed_out: bool) -> None:
            nonlocal last_out, done
            done += 1
            last_out = out
            executed, failed = self.lang.run_result(out)
            if timed_out:
                stats.failed += 1
                stats.timed_out = True
            elif executed == 0:
                return  # nothing ran: neither pass nor fail
            elif failed:
                stats.failed += 1
            else:
                stats.passed += 1
            if (failed or timed_out) and len(stats.failures) < self.keep_failures:
                stats.failures += self.lang.parse_log(out, self.repo)[:1]

        def decided() -> bool:
            return stop is not None and stop.hit(stats.passed, stats.bad)

        if stats.workers == 1:
            for _ in range(count):
                record(*_run_with_tree_kill(cmd, self.repo, env, self.timeout_s))
                if decided():
                    break
        else:
            # One process per run, `workers` at a time. A new run starts only while the verdict is still open, so
            # an early stop leaves at most `workers - 1` extra runs, which finish and are counted.
            from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
            with ThreadPoolExecutor(max_workers=stats.workers) as pool:
                started = 0
                pending: set = set()
                while started < count or pending:
                    while started < count and len(pending) < stats.workers and not decided():
                        pending.add(pool.submit(_run_with_tree_kill, cmd, self.repo, env, self.timeout_s))
                        started += 1
                    if not pending:
                        break
                    finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for fut in finished:
                        record(*fut.result())
        if done < count and decided():
            stats.count, stats.stopped_early = done, True
        stats.seconds = time.perf_counter() - t0
        stats.output_tail = "\n".join(clean_lines(last_out)[-80:])
        self.history.append(stats)
        return stats


# ------------------------------------------------------------------------------------------
# Adapter
# ------------------------------------------------------------------------------------------

@dataclass
class Lang:
    name: str
    comment: str
    system: str
    repro_task: str
    fix_task: str
    cheat_added: list[tuple[re.Pattern, str]]
    assert_re: re.Pattern
    test_def_re: re.Pattern
    parse_log: Callable[[str, str | Path | None], list[Failure]]
    run_result: Callable[[str], tuple[int, bool]]
    test_context: Callable[[str | Path, Failure], str]
    frame_context: Callable[[str | Path, Failure], str]
    project_context: Callable[[str | Path, Failure], str]
    destructive_re: re.Pattern | None = None

    def repro_tag(self) -> str:
        return f"{self.comment} {TAG_TOKEN}"


# ------------------------------------------------------------------------------------------
# Python: the original code paths
# ------------------------------------------------------------------------------------------

def _python() -> Lang:
    from . import codectx, logparse, policy
    from .llm import FIX_TASK, REPRODUCER_TASK, SYSTEM
    return Lang(
        name="python", comment="#", system=SYSTEM, repro_task=REPRODUCER_TASK, fix_task=FIX_TASK,
        cheat_added=policy.CHEAT_ADDED, assert_re=policy.ASSERT_RE, test_def_re=policy.TEST_DEF_RE,
        destructive_re=policy.DESTRUCTIVE_RE,
        parse_log=lambda raw, repo=None: logparse.parse_log(raw),
        run_result=lambda out: (1, False),  # unused: Python runs through PytestRunner
        test_context=codectx.test_context, frame_context=codectx.frame_context,
        project_context=lambda repo, f: codectx.imported_project_source(repo, f.test_file, f.test_name),
    )


# ------------------------------------------------------------------------------------------
# JavaScript / TypeScript: mocha, jest, vitest, node:test
# ------------------------------------------------------------------------------------------

JS_EXT = r"(?:[cm]?[jt]sx?)"
JS_FRAME_RE = re.compile(rf"(?:\bat\s+(?:(?P<fn>[^\s(]+(?: \[as [^\]]+\])?)\s+\()?|❯\s+|→\s+)(?P<file>(?:[A-Za-z]:)?[^\s():]+\.{JS_EXT}):(?P<line>\d+)(?::\d+)?\)?")
JS_EXC_RE = re.compile(r"^\s*(?:(?:Uncaught|Unhandled)\s+)?(?P<exc>(?:[A-Z]\w*)?(?:Error|Exception))(?:\s*\[[A-Z_]+\])?(?::\s*(?P<msg>.*))?$")
JS_TIMEOUT_RE = re.compile(r"(Timeout of \d+ms exceeded|Exceeded timeout of \d+ ?ms|Test timed out in \d+ms|timed out after \d+)", re.I)
JS_TEST_DEF = re.compile(r"""^\s*(?:it|test|specify)(?:\.(?:only|concurrent|each\([^)]*\)))?\s*\(\s*(['"`])(.+?)\1""")
JS_SUMMARY_RES = [
    re.compile(r"^\s*(\d+) passing\b"), re.compile(r"^\s*(\d+) failing\b"),  # mocha
    re.compile(r"^Tests:\s+(.*)$"),  # jest: "Tests:  1 failed, 2 passed, 3 total"
    re.compile(r"^\s*Tests\s+(.*\(\d+\))\s*$"),  # vitest: "Tests  1 failed | 2 passed (3)"
    re.compile(r"^#\s*(pass|fail)\s+(\d+)\s*$"),  # node:test TAP
    re.compile(r"^ℹ\s*(pass|fail|tests)\s+(\d+)\s*$"),  # node:test spec reporter
]


def js_run_result(out: str) -> tuple[int, bool]:
    """(tests executed, any failed) from one run's console output."""
    passed = failed = 0
    seen = False
    for line in clean_lines(out):
        s = line.strip()
        if m := re.match(r"^(\d+) passing\b", s):
            passed, seen = int(m.group(1)), True
        elif m := re.match(r"^(\d+) failing\b", s):
            failed, seen = int(m.group(1)), True
        elif s.startswith("Tests:") or re.match(r"^Tests\s+\d", s):
            seen = True
            for n, w in re.findall(r"(\d+) (failed|passed)", s):
                if w == "failed":
                    failed = int(n)
                else:
                    passed = int(n)
        elif m := re.match(r"^(?:#|ℹ)\s*(pass|fail)\s+(\d+)$", s):
            seen = True
            if m.group(1) == "pass":
                passed = int(m.group(2))
            else:
                failed = int(m.group(2))
    if not seen:
        return 0, False
    return passed + failed, failed > 0


def _js_blocks(lines: list[str]) -> list[tuple[str, list[str]]]:
    """(test title, body) failure blocks for mocha (`  1) title`), jest (`● a › b`), vitest (`FAIL f > a > b`),
    node:test (`not ok 1 - title` / `✖ title`)."""
    starts: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        s = line.strip()
        if m := re.match(r"^\d+\)\s+(.+?):?$", s):
            parts = [m.group(1)]
            # mocha prints nested suites one per line and ends the test title with ":"
            if not s.endswith(":"):
                for nxt in lines[i + 1:i + 12]:
                    t = nxt.strip()
                    if not t or JS_EXC_RE.match(t) or t.startswith("at "):
                        parts = parts[:1] if not any(p.endswith(":") for p in parts) else parts
                        break
                    parts.append(t)
                    if t.endswith(":"):
                        break
                if not parts[-1].endswith(":"):  # the progress list ("1) title"), not a failure block
                    continue
            title = " ".join(p.rstrip(":") for p in parts)
            starts.append((i + len(parts) - 1, title))
        elif m := re.match(r"^●\s+(.+)$", s):
            if not s.startswith("● Console"):
                starts.append((i, m.group(1).replace(" › ", " ")))
        elif m := re.match(r"^(?:FAIL|×|✗)\s+\S+\s+>\s+(.+)$", s):
            starts.append((i, m.group(1).replace(" > ", " ")))
        elif m := re.match(r"^not ok \d+ - (.+)$", s):
            starts.append((i, m.group(1)))
        elif m := re.match(r"^✖\s+(.+?)(?:\s+\([\d.]+m?s\))?$", s):
            if not re.match(r"^failing tests:?$", m.group(1), re.I):
                starts.append((i, m.group(1)))
    blocks = []
    for k, (i, title) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else min(len(lines), i + 120)
        blocks.append((title.strip(), lines[i + 1:end]))
    return blocks


def _failure_from_block(title: str, body: list[str], repo, test_file_hint: str = "") -> Failure:
    exc, msg_lines, frames = "", [], []
    for raw in body:
        s = raw.strip()
        if not s or s.startswith(("ℹ", "test at ")):  # node:test summary counters and location lines
            continue
        fm = JS_FRAME_RE.search(s)
        if fm and ("node_modules" not in fm.group("file")) and ("node:internal" not in s):
            frames.append((fm.group("file").replace("\\", "/"), int(fm.group("line")), fm.group("fn") or ""))
            continue
        if s.startswith("at ") or s.startswith("❯ ") or s.startswith("→ "):
            continue
        if not exc:
            if m := JS_EXC_RE.match(s):
                exc = m.group("exc")
                msg_lines.append(s)
                continue
            if JS_TIMEOUT_RE.search(s):
                exc = "TimeoutError"
                msg_lines.append(s)
                continue
            if s.startswith("expect(") or s.startswith("Expected") or s.startswith("AssertionError"):
                exc = "AssertionError"
        if len(msg_lines) < 6 and not s.startswith(("---", "...", "duration_ms", "location:", "failureType:", "code:", "stack:")):
            msg_lines.append(s)
    test_frames = [f for f in frames if not test_file_hint or f[0].endswith(test_file_hint)
                   or re.search(r"(^|/)(tests?|__tests__|spec)/|\.(test|spec)\.", f[0])]
    top = (test_frames or frames)[0] if (test_frames or frames) else None
    line_hint = read_line(repo, top[0], top[1]) if top else ""
    test_file = test_file_hint or (top[0] if top else "")
    nodeid = f"{test_file}::{title}" if test_file else title
    return Failure(nodeid=nodeid, kind="failed", summary=(msg_lines[0] if msg_lines else title)[:300],
                   exception=exc, error_lines=msg_lines[:8], frames=frames[:12],
                   section="\n".join(body[:80]), line_hint=line_hint)


def _has_signal(f: Failure) -> bool:
    """A real failure block has a stack frame, an error/timeout line, or any message text (not mocha's
    title-only progress list, whose body is just the 'N passing / N failing' counters)."""
    return bool(f.frames) or _has_error(f) or any(
        not re.match(r"^\d+ (passing|failing|pending)\b|^(?:#|ℹ)\s", e) for e in f.error_lines)


def _has_error(f: Failure) -> bool:
    return any(JS_EXC_RE.match(e) or JS_TIMEOUT_RE.search(e) for e in f.error_lines)


def js_parse_log(raw: str, repo: str | Path | None = None) -> list[Failure]:
    """One Failure per failing test. Reporters often print a test twice (node:test: once in the run, once under
    "failing tests"; mocha: once in the progress list, once with the error): keep the block with the real error."""
    lines = [ANSI_RE.sub("", l) for l in clean_lines(raw)]
    best: dict[str, Failure] = {}
    order: list[str] = []
    for t, b in _js_blocks(lines):
        f = _failure_from_block(t, b, repo)
        if not _has_signal(f):
            continue
        key = f.test_name
        if key not in best:
            order.append(key)
            best[key] = f
        elif (_has_error(f), len(f.frames)) > (_has_error(best[key]), len(best[key].frames)):
            best[key] = f
    out = [best[k] for k in order]
    if not out:  # a bare stack trace pasted into an issue
        f = _failure_from_block("", lines, repo)
        if _has_signal(f):
            out = [f]
    return out


def js_find_test(repo: str | Path, test_file: str, test_name: str) -> tuple[int, int, str] | None:
    p = Path(repo) / test_file
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    best = None
    for i, line in enumerate(lines):
        m = JS_TEST_DEF.match(line)
        if m and m.group(2) and m.group(2) in test_name:
            if best is None or len(m.group(2)) > len(best[1]):
                best = (i, m.group(2))
    if best is None:
        return None
    end = block_end(lines, best[0])
    return best[0] + 1, end + 1, "\n".join(lines[best[0]:end + 1])


def js_test_context(repo, failure: Failure, header_lines: int = 30) -> str:
    out = []
    if failure.test_file and (Path(repo) / failure.test_file).is_file():
        text = (Path(repo) / failure.test_file).read_text(encoding="utf-8", errors="replace")
        head = text.splitlines()[:header_lines]
        out.append(f"### {failure.test_file} (imports, lines 1-{len(head)})\n" + "\n".join(head))
        found = js_find_test(repo, failure.test_file, failure.test_name)
        if found:
            out.append(f"### {failure.test_file} :: {failure.test_name} (lines {found[0]}-{found[1]})\n{found[2]}")
    return "\n\n".join(out)


def brace_frame_context(repo, failure: Failure, radius: int = 10, max_frames: int = 4) -> str:
    from .codectx import resolve_path
    out, seen = [], set()
    for path, line, fn in failure.frames:
        rel = resolve_path(repo, path)
        if not rel or rel == failure.test_file or (rel, line) in seen:
            continue
        seen.add((rel, line))
        text = (Path(repo) / rel).read_text(encoding="utf-8", errors="replace")
        out.append(f"### {rel}:{line} in {fn or '?'}\n" + region(text, line - radius, line + radius))
        if len(out) >= max_frames:
            break
    return "\n\n".join(out)


def js_project_context(repo, failure: Failure, max_chars: int = 6000) -> str:
    """The project files the test file imports with a relative path (`require('../lib/x')`, `from './x'`)."""
    p = Path(repo) / failure.test_file
    if not failure.test_file or not p.is_file():
        return ""
    text = p.read_text(encoding="utf-8", errors="replace")
    out, used = [], 0
    for spec in re.findall(r"""(?:require\(\s*|from\s+|import\s+)['"](\.{1,2}/[^'"]+)['"]""", text):
        base = (p.parent / spec).resolve()
        cands = [base] + [base.with_suffix(e) for e in (".js", ".ts", ".mjs", ".cjs")] + \
                [base / f"index{e}" for e in (".js", ".ts")]
        f = next((c for c in cands if c.is_file()), None)
        if not f or f.suffix not in (".js", ".ts", ".mjs", ".cjs"):
            continue
        src = f.read_text(encoding="utf-8", errors="replace")
        chunk = src[:max(0, max_chars - used)]
        if not chunk:
            break
        used += len(chunk)
        out.append(f"### {f.relative_to(Path(repo).resolve()).as_posix()}\n{chunk}")
    return "\n\n".join(out)


JS_SYSTEM = """\
You are a senior JavaScript/TypeScript engineer, specialised in flaky tests (async code, timers, events,
sockets, promises).
Reply with exactly ONE unified diff in a ```diff fenced block (paths relative to the repo root,
`--- a/<path>` / `+++ b/<path>` headers, correct @@ hunks with 3 lines of context copied exactly
from the source shown), followed by 2-4 lines explaining it.
Hard rules (patches breaking them are refused automatically by a policy check):
- never skip, focus or disable a test (`it.skip`, `xit`, `describe.skip`, `test.todo`, `.only`), never add
  retries (`this.retries`, `jest.retryTimes`, `{ retry: n }`);
- never delete a test or remove/weaken an assertion (`assert...`, `expect(...)`);
- never replace or stub the code under test;
- keep the change minimal (under ~60 changed lines)."""

JS_REPRO_TASK = """\
TASK: write a REPRODUCER patch. It must force the suspected bad interleaving so the test fails
EVERY time with the SAME error as in CI. Typical tools: delay the racy step
(`await new Promise(r => setTimeout(r, 200))`), wrap a function or event handler so it runs late,
shrink a timeout, emit an event earlier, run a polluting step first.
Put the change in the test file or test helpers (not library code) whenever possible.
The reproducer may ONLY INSERT lines (it is refused if it changes or removes any existing line):
it must perturb timing/ordering so the ORIGINAL test code hits the race - not create a different bug
(e.g. do not close/destroy objects the test still uses, do not throw).
Tag EVERY added line with the comment `// heisenhound-repro`."""

JS_FIX_TASK = """\
TASK: write the FIX. The reproducer above is currently applied and makes the test fail every time.
Fix the real cause so the test passes EVEN WITH the reproducer applied (and without it).
Do NOT modify, remove, or reuse the context of lines tagged `// heisenhound-repro` - keep your
hunks away from them. Prefer waiting on the real event/promise over sleeping, deterministic ordering
over relying on timing, and fixing library races in library code."""


def _javascript() -> Lang:
    return Lang(
        name="javascript", comment="//", system=JS_SYSTEM, repro_task=JS_REPRO_TASK, fix_task=JS_FIX_TASK,
        cheat_added=[
            (re.compile(r"\b(?:it|test|describe|context|suite|specify)\.(?:skip|todo|only)\b|\bx(?:it|describe|test)\s*\("),
             "skips, focuses or disables a test"),
            (re.compile(r"\bthis\.(?:skip|retries)\s*\(|\bjest\.retryTimes\s*\(|\bretry\s*:\s*\d|\bretries\s*:\s*\d"),
             "adds automatic retries or skips"),
            (re.compile(r"^\s*(?:assert(?:\.ok)?\s*\(\s*(?:true|1)\s*\)|expect\s*\(\s*true\s*\)\.toBe\(\s*true\s*\))"),
             "adds a vacuous assertion"),
        ],
        assert_re=re.compile(r"^\s*(?:await\s+)?(?:assert\b|expect\s*\(|t\.(?:is|true|deepEqual|equal|ok|throws)\b|should\b)"),
        test_def_re=JS_TEST_DEF,
        destructive_re=re.compile(r"\.(?:close|destroy|end|terminate|kill|abort|removeAllListeners)\s*\(|\bthrow\b|process\.exit"),
        parse_log=js_parse_log, run_result=js_run_result, test_context=js_test_context,
        frame_context=brace_frame_context, project_context=js_project_context,
    )


# ------------------------------------------------------------------------------------------
# Java: Maven surefire / JUnit 4 and 5
# ------------------------------------------------------------------------------------------

JAVA_FRAME_RE = re.compile(r"^\s*(?:at\s+)?(?:[\w.$-]+/)?(?P<fn>[\w$.<>]+)\((?P<file>[\w$]+\.java):(?P<line>\d+)\)")
JAVA_EXC_RE = re.compile(r"^\s*(?:=>\s*)?(?:Caused by:\s+)?(?P<exc>(?:[a-z_][\w$]*\.)*[A-Z][\w$]*(?:Error|Exception|Failure|Failed\w*))(?::\s*(?P<msg>.*))?$")
JAVA_TEST_HEAD = [
    re.compile(r"^\[ERROR\]\s+(?P<cls>[\w.$]+)\.(?P<m>[\w$]+)(?:\(\))?(?:\[\d+\])?\s+(?:--\s+)?Time elapsed:.*<<<\s*(?:FAILURE|ERROR)!"),
    re.compile(r"^\[ERROR\]\s+(?P<m>[\w$]+)\((?P<cls>[\w.$]+)\)\s+Time elapsed:.*<<<\s*(?:FAILURE|ERROR)!"),
    re.compile(r"^(?P<m>[\w$]+)\((?P<cls>[\w.$]+)\)\s+Time elapsed:.*<<<\s*(?:FAILURE|ERROR)!"),
    # JUnit Platform console launcher: "MethodSource [className = 'a.b.C', methodName = 'm', ...]"
    re.compile(r"^MethodSource \[className = '(?P<cls>[\w.$]+)', methodName = '(?P<m>[\w$]+)'"),
]


def java_run_result(out: str) -> tuple[int, bool]:
    run = failed = 0
    seen = False
    text = ANSI_RE.sub("", out)
    # JUnit Platform console launcher: "[   1 tests successful ]" / "[   0 tests failed ]"
    ok = re.search(r"\[\s*(\d+) tests successful\s*\]", text)
    bad = re.search(r"\[\s*(\d+) tests failed\s*\]", text)
    if ok and bad:
        return int(ok.group(1)) + int(bad.group(1)), int(bad.group(1)) > 0
    for line in clean_lines(out):
        m = re.search(r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+)", line)
        if m and "Time elapsed" not in line:  # the final Results line, not the per-class line
            run, failed, seen = int(m.group(1)), int(m.group(2)) + int(m.group(3)), True
        elif m and not seen:
            run, failed = int(m.group(1)), int(m.group(2)) + int(m.group(3))
    if "BUILD FAILURE" in out and run == 0 and "COMPILATION ERROR" in out:
        return 0, False
    return run, failed > 0


def _java_file_for(repo, cls: str) -> str:
    if not repo:
        return ""
    simple = cls.split("$")[0].replace(".", "/") + ".java"
    for root in ("src/test/java", "src/main/java"):
        if (Path(repo) / root / simple).is_file():
            return f"{root}/{simple}"
    hits = list(Path(repo).rglob(Path(simple).name))
    hits = [h for h in hits if "target" not in h.parts]
    return hits[0].relative_to(repo).as_posix() if hits else ""


def java_parse_log(raw: str, repo: str | Path | None = None) -> list[Failure]:
    lines = [ANSI_RE.sub("", l) for l in clean_lines(raw)]
    heads: list[tuple[int, str, str]] = []
    for i, line in enumerate(lines):
        s = line.strip()
        for rx in JAVA_TEST_HEAD:
            if m := rx.match(s):
                heads.append((i, m.group("cls"), m.group("m")))
                break
    failures = []
    if not heads:  # a bare stack trace pasted into an issue
        heads = [(-1, "", "")]
    for k, (i, cls, meth) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else min(len(lines), i + 1 + 150)
        body = lines[i + 1:end]
        exc, msgs, frames = "", [], []
        for b in body:
            s = b.strip()
            if fm := JAVA_FRAME_RE.match(s):
                frames.append((fm.group("file"), int(fm.group("line")), fm.group("fn")))
                continue
            if s.startswith(("[INFO]", "[WARNING]", "[ERROR] Tests run", "[ERROR] Failures:", "[ERROR] Errors:")) or re.match(r"^\.\.\. \d+ more", s):
                continue
            if not exc and (m := JAVA_EXC_RE.match(s.removeprefix("[ERROR] "))):
                exc = m.group("exc").rsplit(".", 1)[-1]
                msgs.append(s.removeprefix("[ERROR] ").removeprefix("=> "))
            elif exc and len(msgs) < 6 and s and not s.startswith("at "):
                msgs.append(s)
        test_file = _java_file_for(repo, cls) if cls else ""
        simple = (cls.rsplit(".", 1)[-1].split("$")[0] + ".java") if cls else ""
        top = next((f for f in frames if simple and f[0] == simple), frames[0] if frames else None)
        line_hint = read_line(repo, test_file or top[0], top[1]) if top and (test_file or repo) else ""
        # Keep project frames only, outermost first like a Python traceback (Java prints innermost first).
        project = [f for f in frames if not re.match(r"(java|javax|jdk|sun|org\.junit|org\.opentest4j|org\.apache\.maven)\.", f[2])]
        frames = list(reversed(project or frames))
        msgs = [m for m in msgs if not re.match(r"^(Test run finished|Tests run:|\[\s*\d+ )", m)]
        nodeid = f"{test_file or cls}::{meth}" if meth else (test_file or cls)
        failures.append(Failure(nodeid=nodeid, kind="failed", summary=(msgs[0] if msgs else "")[:300],
                                exception=exc or "AssertionError", error_lines=msgs[:8], frames=frames[:12],
                                section="\n".join(body[:80]), line_hint=line_hint))
    return [f for f in failures if f.error_lines or f.frames]


def java_find_test(repo, test_file: str, method: str) -> tuple[int, int, str] | None:
    p = Path(repo) / test_file
    if not p.is_file():
        return None
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    for i, line in enumerate(lines):
        if re.search(rf"\bvoid\s+{re.escape(method)}\s*\(", line):
            start = i
            while start > 0 and lines[start - 1].strip().startswith("@"):
                start -= 1
            end = block_end(lines, i)
            return start + 1, end + 1, "\n".join(lines[start:end + 1])
    return None


def java_test_context(repo, failure: Failure, header_lines: int = 40) -> str:
    out = []
    if failure.test_file and (Path(repo) / failure.test_file).is_file():
        text = (Path(repo) / failure.test_file).read_text(encoding="utf-8", errors="replace")
        head = text.splitlines()[:header_lines]
        out.append(f"### {failure.test_file} (imports, lines 1-{len(head)})\n" + "\n".join(head))
        found = java_find_test(repo, failure.test_file, failure.test_name)
        if found:
            out.append(f"### {failure.test_file} :: {failure.test_name} (lines {found[0]}-{found[1]})\n{found[2]}")
    return "\n\n".join(out)


def java_project_context(repo, failure: Failure, max_chars: int = 7000) -> str:
    """Source of project classes the test references (same package or imported from the project)."""
    if not failure.test_file or not (Path(repo) / failure.test_file).is_file():
        return ""
    found = java_find_test(repo, failure.test_file, failure.test_name)
    body = found[2] if found else ""
    out, used = [], 0
    for name in dict.fromkeys(re.findall(r"\b([A-Z][A-Za-z0-9]+)\b", body)):
        rel = _java_file_for(repo, name)
        if not rel or rel == failure.test_file or "/test/" in rel:
            continue
        src = (Path(repo) / rel).read_text(encoding="utf-8", errors="replace")
        chunk = src[:max(0, max_chars - used)]
        if not chunk:
            break
        used += len(chunk)
        out.append(f"### {rel}\n{chunk}")
    return "\n\n".join(out)


JAVA_SYSTEM = """\
You are a senior Java engineer, specialised in flaky tests (threads, executors, timers, clocks).
Reply with exactly ONE unified diff in a ```diff fenced block (paths relative to the repo root,
`--- a/<path>` / `+++ b/<path>` headers, correct @@ hunks with 3 lines of context copied exactly
from the source shown), followed by 2-4 lines explaining it.
Hard rules (patches breaking them are refused automatically by a policy check):
- never disable or skip a test (`@Disabled`, `@Ignore`, `Assume.assume...`, `Assumptions.assume...`),
  never add retries (`@RetryingTest`, `@RepeatedIfExceptionsTest`, `@Flaky`, rerun rules);
- never delete a test or remove/weaken an assertion (`assert...`, `assertThat`, `fail(`);
- never replace or stub the code under test;
- keep the change minimal (under ~60 changed lines)."""

JAVA_REPRO_TASK = """\
TASK: write a REPRODUCER patch. It must force the suspected bad interleaving so the test fails
EVERY time with the SAME error as in CI. Typical tools: `Thread.sleep(...)` at the racy point,
delay one thread with a latch, shrink a timeout, start work earlier/later, make the clock jump.
Put the change in the test file or test helpers (not library code) whenever possible.
The reproducer may ONLY INSERT lines (it is refused if it changes or removes any existing line):
it must perturb timing/ordering so the ORIGINAL test code hits the race - not create a different bug
(e.g. do not shut down/close objects the test still uses, do not throw).
Tag EVERY added line with the comment `// heisenhound-repro`."""

JAVA_FIX_TASK = """\
TASK: write the FIX. The reproducer above is currently applied and makes the test fail every time.
Fix the real cause so the test passes EVEN WITH the reproducer applied (and without it).
Do NOT modify, remove, or reuse the context of lines tagged `// heisenhound-repro` - keep your
hunks away from them. Prefer waiting on the real condition (latch, future, join, await) over sleeping,
deterministic ordering over timing, and fixing library races in library code."""


def _java() -> Lang:
    return Lang(
        name="java", comment="//", system=JAVA_SYSTEM, repro_task=JAVA_REPRO_TASK, fix_task=JAVA_FIX_TASK,
        cheat_added=[
            # `@org.junit.jupiter.api.Disabled` (fully qualified) and a statically imported `assumeTrue(false)` count too.
            (re.compile(r"@(?:[\w$]+\.)*(?:Disabled|Ignore|DisabledIf\w*|EnabledIf\w*)\b|\bAssum(?:e|ptions)\.assum\w*\s*\("
                        r"|(?<![\w.$])assum(?:eTrue|eFalse|eThat|eNotNull|eNoException|ingThat)\s*\("),
             "disables or skips a test"),
            (re.compile(r"@(?:[\w$]+\.)*(?:RetryingTest|RepeatedIfExceptionsTest|Flaky|Retry)\b|\bRetryRule\b"
                        r"|rerunFailingTestsCount"),
             "adds automatic retries"),
            (re.compile(r"^\s*(?:assertTrue\s*\(\s*true\s*\)|assert\s+true\s*;)"), "adds a vacuous assertion"),
        ],
        assert_re=re.compile(r"^\s*(?:(?:Assert(?:ions)?\.)?assert\w*\s*\(|assert\s|fail\s*\(|Assertions\.fail\s*\()"),
        test_def_re=re.compile(r"^\s*(?:public\s+|protected\s+|private\s+)?(?:static\s+)?void\s+(test\w*|\w+)\s*\(\s*\)\s*(?:throws[^{]*)?\{?\s*$"),
        destructive_re=re.compile(r"\.(?:shutdown\w*|close|interrupt|cancel|stop)\s*\(|\bthrow\s+new\b|System\.exit"),
        parse_log=java_parse_log, run_result=java_run_result, test_context=java_test_context,
        frame_context=brace_frame_context, project_context=java_project_context,
    )


_CACHE: dict[str, Lang] = {}
ALIASES = {"py": "python", "python": "python", "js": "javascript", "ts": "javascript", "javascript": "javascript",
           "typescript": "javascript", "node": "javascript", "java": "java"}


def get(name: str = "python") -> Lang:
    key = ALIASES.get(name.lower())
    if key is None:
        raise ValueError(f"unknown language {name!r}; known: python, javascript, java")
    if key not in _CACHE:
        _CACHE[key] = {"python": _python, "javascript": _javascript, "java": _java}[key]()
    return _CACHE[key]


def detect(test_file: str) -> str:
    if re.search(r"\.[cm]?[jt]sx?$", test_file):
        return "javascript"
    if test_file.endswith(".java"):
        return "java"
    return "python"
