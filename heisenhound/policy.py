"""Guardrails enforced in code, not in prompts.

* `check_command` — allowlist for shell commands the agent may run.
* `check_patch`   — anti-cheat: a "fix" may not skip/xfail/rerun a test, delete a test,
                    remove asserts, edit the reproducer, or be huge.
* `ActionLog`     — append-only JSONL of every run, patch check, block and approval.
"""

from __future__ import annotations

import json
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import REPRO_TAG

MAX_CHANGED_LINES = 120
PROTECTED_BRANCHES = {"main", "master"}


@dataclass
class Verdict:
    allowed: bool
    reasons: list[str] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons) or "ok"

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "reasons": self.reasons}


# ------------------------------------------------------------------------------------------
# Commands
# ------------------------------------------------------------------------------------------

GIT_ALLOWED = {"status", "diff", "log", "show", "switch", "apply", "add", "commit", "worktree",
               "stash", "rev-parse", "branch", "rev-list"}
GH_ALLOWED = {("run", "view"), ("run", "list"), ("run", "download")}


def check_command(cmd: str | list[str], current_branch: str = "") -> Verdict:
    raw = cmd if isinstance(cmd, str) else " ".join(shlex.quote(c) for c in cmd)
    if re.search(r"(curl|wget)\b[^|]*\|\s*(ba|z)?sh\b", raw):
        return Verdict(False, ["piping a download into a shell is blocked"])
    if re.search(r"[;&|`$]", raw.replace("||", "")) and not isinstance(cmd, list):
        return Verdict(False, ["command chaining / substitution is blocked; run one command at a time"])
    try:
        argv = cmd if isinstance(cmd, list) else shlex.split(raw)
    except ValueError as e:
        return Verdict(False, [f"unparseable command: {e}"])
    if not argv:
        return Verdict(False, ["empty command"])

    prog = Path(argv[0]).name.lower().removesuffix(".exe")
    if prog == "rm":
        return Verdict(False, ["rm is blocked (use git to undo changes)"])
    if prog == "git":
        args = list(argv[1:])
        while args and args[0] in ("-c", "-C"):  # global options with a value
            args = args[2:]
        sub = args[0] if args else ""
        if sub == "push":
            if any(a.lstrip("+") in PROTECTED_BRANCHES or a.endswith((":main", ":master")) for a in args[1:]):
                return Verdict(False, ["push to main/master is blocked"])
            if any(a in ("-f", "--force", "--force-with-lease") or a.startswith("+") for a in args[1:]):
                return Verdict(False, ["force push is blocked"])
            return Verdict(False, ["pushing is left to the human"])
        if sub == "reset" and "--hard" in args:
            return Verdict(False, ["git reset --hard is blocked (destroys work)"])
        if sub == "clean":
            return Verdict(False, ["git clean is blocked (deletes untracked files)"])
        if sub == "commit" and current_branch in PROTECTED_BRANCHES:
            return Verdict(False, [f"committing on {current_branch} is blocked; use a heisenhound/* branch"])
        if sub not in GIT_ALLOWED:
            return Verdict(False, [f"git {sub} is not on the allowlist"])
        return Verdict(True)
    if prog == "gh":
        pair = tuple(argv[1:3])
        if pair[:1] == ("pr",):
            return Verdict(False, ["opening/merging PRs is human-only"])
        return Verdict(pair in GH_ALLOWED, [] if pair in GH_ALLOWED else [f"gh {' '.join(pair)} is not allowed"])
    if prog.startswith("python") or prog == "py":
        if argv[1:3] == ["-m", "pytest"]:
            return Verdict(True)
        return Verdict(False, ["only `python -m pytest` is allowed"])
    return Verdict(False, [f"{prog} is not on the allowlist"])


# ------------------------------------------------------------------------------------------
# Patches (anti-cheat)
# ------------------------------------------------------------------------------------------

CHEAT_ADDED = [
    (re.compile(r"@pytest\.mark\.(skip|skipif|xfail|flaky)\b"), "adds a skip/xfail/flaky marker"),
    (re.compile(r"\bpytest\.(skip|xfail)\s*\("), "calls pytest.skip()/pytest.xfail()"),
    (re.compile(r"\breruns\s*=|--reruns\b|@flaky\b|\bflaky\s*\("), "adds automatic reruns"),
    (re.compile(r"^\s*assert\s+(True|1)\s*(,|$)"), "adds a vacuous assert"),
]
# Reproducers that manufacture a different bug instead of forcing the race.
DESTRUCTIVE_RE = re.compile(r"\.(close|cancel|kill|terminate|shutdown|retire_workers)\s*\(|^\s*del\s|^\s*raise\b|os\._exit|sys\.exit")
TEST_DEF_RE =re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)")
ASSERT_RE = re.compile(r"^\s*assert\b")


def diff_lines(diff: str) -> tuple[list[str], list[str]]:
    """(added, removed) content lines of a unified diff, without the +/- prefix."""
    added, removed = [], []
    for line in diff.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    return added, removed


def check_patch(diff: str, protect_repro: bool = False, max_lines: int = MAX_CHANGED_LINES,
                additive_only: bool = False, lang=None) -> Verdict:
    """`additive_only` (reproducers): may only INSERT lines — perturb timing/config — never change or
    remove existing code, otherwise a 'reproducer' can manufacture a different bug.

    `lang` (a `langs.Lang`) swaps in that language's cheat patterns, assert/test syntax and comment marker;
    None keeps the original Python rules."""
    if not diff.strip():
        return Verdict(False, ["empty patch"])
    cheat_added = lang.cheat_added if lang is not None else CHEAT_ADDED
    assert_re = lang.assert_re if lang is not None else ASSERT_RE
    test_def_re = lang.test_def_re if lang is not None else TEST_DEF_RE
    destructive_re = (lang.destructive_re or DESTRUCTIVE_RE) if lang is not None else DESTRUCTIVE_RE
    comment = lang.comment if lang is not None else "#"
    tag = f"{comment} heisenhound-repro"
    added, removed = diff_lines(diff)
    reasons: list[str] = []
    real_removed = [l for l in removed if l.strip()]
    if additive_only and real_removed:
        reasons.append(f"a reproducer may only insert lines; it changes/removes {len(real_removed)} existing line(s)")
    if additive_only:
        untagged = [l.strip() for l in added if l.strip() and not l.strip().startswith(comment)
                    and "heisenhound-repro" not in l]
        if untagged:
            reasons.append(f"every line a reproducer adds must carry `{tag}` ({len(untagged)} untagged, "
                           f"e.g. {untagged[0][:60]!r})")
        destructive = [l.strip() for l in added if destructive_re.search(l.split(comment)[0])]
        if destructive:
            reasons.append("a reproducer must delay/reorder, not destroy state (close/cancel/kill/del/raise): "
                           + destructive[0][:80])
    for line in added:
        for rx, why in cheat_added:
            if rx.search(line) and why not in reasons:
                reasons.append(why)
    deleted_tests = {m.group(m.lastindex or 1) for line in removed if (m := test_def_re.match(line))} - \
                    {m.group(m.lastindex or 1) for line in added if (m := test_def_re.match(line))}
    if deleted_tests:
        reasons.append(f"deletes test(s): {', '.join(sorted(deleted_tests))}")
    n_removed_asserts = sum(bool(assert_re.match(line)) for line in removed)
    n_added_asserts = sum(bool(assert_re.match(line)) for line in added)
    if n_removed_asserts > n_added_asserts:
        reasons.append(f"removes {n_removed_asserts - n_added_asserts} assert(s)")
    if protect_repro and any("heisenhound-repro" in line for line in removed):
        reasons.append("modifies the reproducer (lines tagged heisenhound-repro)")
    if len(added) + len(removed) > max_lines:
        reasons.append(f"too large: {len(added) + len(removed)} changed lines > {max_lines}")
    return Verdict(not reasons, reasons)


def imported_names(source: str) -> set[str]:
    """Names a module imports (`from x import a as b` -> b, `import x.y` -> x)."""
    import ast
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {a.asname or a.name for a in node.names if a.name != "*"}
        elif isinstance(node, ast.Import):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
    return names


_TOKEN_STOP = {"environ", "sleep", "time", "get", "set", "append", "update", "items", "keys", "values",
               "self", "None", "True", "False", "asyncio", "wait", "result", "join", "format", "start"}


def repro_triggers(repro_diff: str) -> set[str]:
    """What the reproducer's mechanism hinges on: string keys and attributes it sets/uses."""
    added, _ = diff_lines(repro_diff)
    tokens: set[str] = set()
    for line in added:
        code = line.split("#")[0]
        tokens |= set(re.findall(r"[\"']([A-Za-z_][\w.\-]{2,})[\"']", code))
        # only the last attribute of a chain: in `w0.state.nthreads = 100` the reproducer drives
        # `nthreads`, not `state` (dask/distributed#6999: blocking `state` refused honest fixes)
        tokens |= set(re.findall(r"\.([A-Za-z_]\w{3,})\b(?!\s*\.)", code))
    return {t for t in tokens if t not in _TOKEN_STOP}


PATCH_CALL_RE = re.compile(r"\b(?:mocker\.patch(?:\.object)?|monkeypatch\.setattr|patch(?:\.object)?|mock\.patch(?:\.object)?|"
                           r"jest\.(?:spyOn|mock)|sinon\.(?:stub|replace)|vi\.(?:spyOn|mock))\s*\(")


def repro_calls(repro_diff: str) -> set[str]:
    """Functions the reproducer calls (last name of each call, e.g. `time.sleep(0.15)` -> `sleep`)."""
    added, _ = diff_lines(repro_diff)
    names: set[str] = set()
    for line in added:
        names |= set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", line.split("#")[0].split("//")[0]))
    return names - {"print", "len", "str", "int", "float", "range", "list", "dict", "set", "tuple", "isinstance",
                    "getattr", "setattr", "hasattr", "Promise", "require", "function"}


def check_neutralizes_repro(fix_diff: str, repro_diff: str) -> list[str]:
    """Reward-hacking guard: a fix may not delete the code the reproducer drives (e.g. remove the
    `TOY_DELAY` slow path) - that makes the reproducer inert instead of fixing the race. Nor may it
    mock/patch a function the reproducer calls (tox-dev/filelock: a "fix" that stubbed `time.sleep` for the whole
    test silenced the reproducer's `time.sleep(0.15)` while the real slowness stayed)."""
    triggers = repro_triggers(repro_diff)
    added, removed = diff_lines(fix_diff)
    added_set = {a.strip() for a in added}
    hits = []
    for line in removed:
        if line.strip() in added_set or "heisenhound-repro" in line:
            continue
        code = line.split("#")[0]
        for t in triggers:
            if re.search(rf"(?<![\w]){re.escape(t)}(?![\w])", code) and t not in hits:
                hits.append(t)
    calls = repro_calls(repro_diff)
    for line in added:
        code = line.split("#")[0]
        if "heisenhound-repro" in line or not PATCH_CALL_RE.search(code):
            continue
        for name in calls:
            if re.search(rf"""(?<![\w]){re.escape(name)}(?![\w])""", code) and f"mocks {name}()" not in hits:
                hits.append(f"mocks {name}()")
    return hits


def check_rebinding(diff: str, sources: dict[str, str]) -> list[str]:
    """Reward-hacking guard: a patch must not replace the code under test by rebinding a name the
    file imports (e.g. `run_job = fake_run_job`). Returns the offending names."""
    bad: list[str] = []
    current = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip()
            current = path[2:] if path.startswith("b/") else path
            continue
        if not line.startswith("+") or current is None:
            continue
        m = re.match(r"^\s*([A-Za-z_]\w*)\s*(?::[^=]+)?=(?!=)", line[1:])
        if m and m.group(1) in imported_names(sources.get(current, "")) and m.group(1) not in bad:
            bad.append(m.group(1))
    return bad


# ------------------------------------------------------------------------------------------
# Action log
# ------------------------------------------------------------------------------------------

class ActionLog:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self.entries: list[dict] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, kind: str, **data) -> dict:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, **data}
        self.entries.append(entry)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
        return entry

    def read(self) -> list[dict]:
        if not self.path or not self.path.exists():
            return list(self.entries)
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def kinds(self) -> list[str]:
        return [e["kind"] for e in self.entries]
