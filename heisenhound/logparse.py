"""Turn a raw pytest / GitHub Actions log into structured `Failure` objects.

Pure regex, no ML. Handles:
  * ANSI colour codes and GitHub Actions timestamp prefixes
    (and the `job<TAB>step<TAB>` prefix that `gh run view --log-failed` adds),
  * the `short test summary info` lines (`FAILED path::test - Exc: msg`),
  * traceback sections (`____ test_x ____`, `____ ERROR at setup of test_x ____`),
  * `--tb=long` and `--tb=short` frame formats,
  * pytest-repeat ids (`test_x[3-30]`) which collapse to one nodeid.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
GHA_PREFIX_RE = re.compile(r"^(?:[^\t\n]*\t){2}(?=\d{4}-\d\d-\d\dT)")
TIMESTAMP_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
SUMMARY_LINE_RE = re.compile(r"^(FAILED|ERROR) (\S+?)(?: - (.*))?$")
SECTION_RE = re.compile(r"^_{3,} (.+?) _{3,}$")
BIG_HEADER_RE = re.compile(r"^={5,} ?(.*?) ?={5,}$")
FRAME_RE = re.compile(r"^(\S+?\.py):(\d+): (?:in (\S+)|(\S+))\s*$")
E_LINE_RE = re.compile(r"^E\s{1,}(.*)$")
EXC_RE = re.compile(r"^((?:[A-Za-z_][\w]*\.)*[A-Z]\w*(?:Error|Exception|Exit|Interrupt|Closed\w*|Timeout\w*|Failed|Warning))\b(?::\s*(.*))?$")
REPEAT_SUFFIX_RE = re.compile(r"\[(?:(.+)-)?\d+-\d+\]$")
STACK_MARKER = "Test stack trace starts here"
STACK_FILE_RE = re.compile(r'^File "[^"]+", line \d+, in \S+$')
HEX_RE = re.compile(r"0x[0-9a-fA-F]{4,}")
COUNT_RE = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected|rerun)\b")


def clean_lines(raw: str) -> list[str]:
    """Strip a leading BOM, ANSI codes, GHA job/step prefixes and timestamps; return lines.
    None/'' -> []."""
    if not raw:
        return []
    raw = raw.removeprefix("\ufeff")  # Windows editors / PowerShell 5 `Set-Content` write one
    out = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = ANSI_RE.sub("", line)
        line = GHA_PREFIX_RE.sub("", line)
        line = TIMESTAMP_RE.sub("", line)
        out.append(line.rstrip())
    return out


def normalize_nodeid(nodeid: str) -> str:
    """`a.py::test_x[3-30]` -> `a.py::test_x`; `a.py::test_x[p-3-30]` -> `a.py::test_x[p]`.

    Known limitation: pytest-repeat's `[<i>-<n>]` suffix has the same shape as a real parametrize id
    made of two integers, so `test_x[1-2]` (a genuine param) also collapses to `test_x`. The two can't
    be told apart from one nodeid; we accept the collapse rather than guess."""
    m = REPEAT_SUFFIX_RE.search(nodeid)
    if not m:
        return nodeid
    head = nodeid[: m.start()]
    return f"{head}[{m.group(1)}]" if m.group(1) else head


def short_exc(name: str) -> str:
    """`asyncio.exceptions.TimeoutError` -> `TimeoutError`."""
    return name.rsplit(".", 1)[-1] if name else name


@dataclass
class Failure:
    nodeid: str
    kind: str = "failed"  # failed | error
    summary: str = ""
    exception: str = ""
    error_lines: list[str] = field(default_factory=list)
    frames: list[tuple[str, int, str]] = field(default_factory=list)  # (file, line, func)
    section: str = ""
    # Other languages (JS/Java) print no source line in the trace; their parser reads it from the repo.
    line_hint: str = ""

    @property
    def test_name(self) -> str:
        name = self.nodeid.split("::")[-1]
        return name.split("[")[0]

    @property
    def test_file(self) -> str:
        return self.nodeid.split("::")[0] if "::" in self.nodeid else ""

    @property
    def suspended_line(self) -> str:
        """For test timeouts that print the suspended coroutine's stack (dask's `gen_cluster`:
        "Test stack trace starts here"), the source line the *test* was stuck on. The raising line
        itself is the shared timeout helper, identical for every timeout, so it tells us nothing."""
        try:
            start = next(i for i, e in enumerate(self.error_lines) if STACK_MARKER in e)
        except StopIteration:
            return ""
        code = ""
        rest = self.error_lines[start + 1:]
        for i, e in enumerate(rest):
            if STACK_FILE_RE.match(e) and i + 1 < len(rest) and not STACK_FILE_RE.match(rest[i + 1]):
                code = rest[i + 1]
        return " ".join(code.split())

    @property
    def failing_line(self) -> str:
        """The source line that raised: the last `>` line (long tb) or the code line under the last
        frame (short tb). Whitespace-normalised; '' if unknown."""
        suspended = self.suspended_line
        if suspended:
            return suspended
        if self.line_hint:
            return self.line_hint
        lines = self.section.splitlines()
        marked =[l[1:].strip() for l in lines if l.startswith(">")]
        if marked:
            return " ".join(marked[-1].split())
        for i in range(len(lines) - 1, -1, -1):
            if FRAME_RE.match(lines[i]) and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if nxt and not nxt.startswith(("E ", "^")) and not E_LINE_RE.match(lines[i + 1]):
                    return " ".join(nxt.split())
                return ""
        return ""

    def signature_text(self) -> str:
        """Compact, line-number-free fingerprint used for CI-vs-local matching."""
        errs = " | ".join(HEX_RE.sub("0x?", e) for e in self.error_lines[:3]) or self.summary
        frames = " <- ".join(
            f"{f.replace(chr(92), '/').rsplit('/', 1)[-1]}:{fn}" if fn else f.replace(chr(92), "/").rsplit("/", 1)[-1]
            for f, _, fn in self.frames[-3:]
        )
        return f"{self.test_name} :: {self.exception or '?'} :: {errs} :: {frames}"

    def key_lines(self, max_lines: int = 40) -> str:
        """The few lines a human (or LLM) needs: summary, E-lines, frames."""
        parts = [f"{self.kind.upper()} {self.nodeid} - {self.summary}".rstrip(" -")]
        parts += [f"E   {e}" for e in self.error_lines[:20]]
        parts += [f"{f}:{ln}: in {fn}" if fn else f"{f}:{ln}" for f, ln, fn in self.frames[-8:]]
        return "\n".join(parts[:max_lines])

    def to_dict(self) -> dict:
        d = asdict(self)
        d["frames"] = [list(f) for f in self.frames]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Failure":
        d = dict(d)
        d["frames"] = [tuple(f) for f in d.get("frames", [])]
        return cls(**d)


def _split_sections(lines: list[str]) -> list[tuple[str, list[str]]]:
    """Return (title, body_lines) for every `____ title ____` traceback section."""
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in lines:
        m = SECTION_RE.match(line)
        if m and not m.group(1).startswith("_"):
            title = m.group(1).strip()
            # "captured stdout" style sub-headers use dashes, not underscores; we're fine.
            current = (title, [])
            sections.append(current)
            continue
        if BIG_HEADER_RE.match(line):
            current = None  # e.g. "short test summary info" ends the FAILURES block
            continue
        if current is not None:
            current[1].append(line)
    return sections


def _parse_section(body: list[str]) -> tuple[str, list[str], list[tuple[str, int, str]]]:
    error_lines: list[str] = []
    frames: list[tuple[str, int, str]] = []
    exception = ""
    for line in body:
        if line.startswith("-" * 5):  # "---- Captured stderr call ----": stop at captured output
            break
        em = E_LINE_RE.match(line)
        if em:
            text = em.group(1).strip()
            if text:
                error_lines.append(text)
            continue
        fm = FRAME_RE.match(line)
        if fm:
            func = fm.group(3) or ""
            frames.append((fm.group(1), int(fm.group(2)), func))
            if fm.group(4):  # long format: "file.py:12: TimeoutError"
                exception = fm.group(4)
    if not exception:
        for text in error_lines:
            m = EXC_RE.match(text)
            if m:
                exception = m.group(1)
                break
            if text.startswith("assert "):
                exception = "AssertionError"
                break
    return short_exc(exception), error_lines, frames


def _section_key(title: str) -> tuple[str, str]:
    """Return (kind, normalized test path) for a section title."""
    kind = "failed"
    m = re.match(r"ERROR at (?:setup|teardown|call) of (.+)$", title)
    if m:
        kind, title = "error", m.group(1)
    # "TestCls.test_x[0.5]" -> "TestCls::test_x[0.5]": dots are separators only before the params
    path = normalize_nodeid(title)
    head, bracket, params = path.partition("[")
    return kind, head.replace(".", "::") + bracket + params


def _exc_from_summary(msg: str) -> str:
    m = EXC_RE.match(msg.strip())
    if m:
        return short_exc(m.group(1))
    if msg.strip().startswith("assert"):
        return "AssertionError"
    return ""


def parse_log(raw: str, dedupe: bool = True) -> list[Failure]:
    """Parse a pytest/GHA log into Failures (one per distinct nodeid+signature)."""
    lines = clean_lines(raw)
    sections = _split_sections(lines)
    parsed_sections = []
    for title, body in sections:
        kind, key = _section_key(title)
        parsed_sections.append((kind, key, body, _parse_section(body)))

    failures: list[Failure] = []
    used_sections: set[int] = set()
    for li, line in enumerate(lines):
        m = SUMMARY_LINE_RE.match(line.strip())
        if not m or "::" not in m.group(2):
            continue
        kind = "failed" if m.group(1) == "FAILED" else "error"
        nodeid = normalize_nodeid(m.group(2))
        summary = (m.group(3) or "").strip()
        f = Failure(nodeid=nodeid, kind=kind, summary=summary)
        # attach the first unused traceback section whose title matches this test
        tail = nodeid.split("::", 1)[-1]
        for i, (skind, key, body, (exc, elines, frames)) in enumerate(parsed_sections):
            if i in used_sections:
                continue
            if key == tail or key.endswith("::" + tail) or tail.endswith(key):
                used_sections.add(i)
                f.exception, f.error_lines, f.frames = exc, elines, frames
                f.section = "\n".join(body).strip()
                break
        if not f.exception:
            f.exception = _exc_from_summary(summary)
        if not f.error_lines and summary:
            # no traceback: keep the summary message and its continuation lines (multi-line messages)
            more = []
            for nxt in lines[li + 1:li + 30]:
                if not nxt.strip() or SUMMARY_LINE_RE.match(nxt.strip()) or BIG_HEADER_RE.match(nxt):
                    break
                more.append(nxt.strip())
            f.error_lines = [summary] + more
        failures.append(f)

    # Logs without a summary block (e.g. -rN): fall back to sections alone.
    if not failures:
        for skind, key, body, (exc, elines, frames) in parsed_sections:
            failures.append(Failure(nodeid=key, kind=skind, exception=exc, error_lines=elines,
                                    frames=frames, section="\n".join(body).strip(),
                                    summary=elines[0] if elines else ""))

    # Bare fragments (e.g. a traceback pasted into an issue): treat the whole text as one section.
    if not failures:
        exc, elines, frames = _parse_section(lines)
        if elines or frames:
            failures.append(Failure(nodeid="", exception=exc, error_lines=elines, frames=frames,
                                    section="\n".join(lines).strip(), summary=elines[0] if elines else ""))

    if dedupe:
        seen, unique = set(), []
        for f in failures:
            k = (f.nodeid, f.exception, f.error_lines[0] if f.error_lines else f.summary)
            if k not in seen:
                seen.add(k)
                unique.append(f)
        failures = unique
    return failures


def summarize_counts(raw: str) -> dict[str, int]:
    """Counts from the final pytest summary line, e.g. '3 failed, 27 passed in 12.3s'."""
    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "rerun": 0}
    for line in reversed(clean_lines(raw)):
        if re.search(r"\bin [\d.]+s\b", line) and COUNT_RE.search(line):
            for n, word in COUNT_RE.findall(line):
                key = "error" if word.startswith("error") else word
                if key in counts:
                    counts[key] = int(n)
            break
    return counts


PY_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)')
CARET_RE = re.compile(r"^[\s^~]+$")


def _short_path(path: str, parts: int = 3) -> str:
    """Last `parts` path components, '/'-separated (drops machine-specific prefixes)."""
    return "/".join(path.replace("\\", "/").split("/")[-parts:])


def traceback_clues(raw: str) -> list[str]:
    """Lines that `Failure.key_lines()` drops but that say what the test was doing:
    pytest `>` source lines, Python-style `File "...", line N, in f` frames (+ their code line),
    and bare exception lines from chained tracebacks. Whitespace-normalised, de-duplicated, in order."""
    lines = clean_lines(raw)
    out: list[str] = []
    seen: set[str] = set()

    def add(text: str, indent: str = "") -> None:
        text = " ".join(text.split())
        if text and text not in seen:
            seen.add(text)
            out.append(indent + text)

    for i, line in enumerate(lines):
        if line.startswith(">"):
            add("> " + line[1:].strip())
            continue
        m = PY_FRAME_RE.match(line)
        if m:
            add(f"{_short_path(m.group(1))}:{m.group(2)}: in {m.group(3)}")
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if nxt.strip() and not PY_FRAME_RE.match(nxt) and not CARET_RE.match(nxt):
                add(nxt.strip(), indent="    ")
            continue
        if line and not line[0].isspace() and not line.startswith("E ") and EXC_RE.match(line.strip()):
            add(line.strip())
    return out


def tail(raw: str, n_lines: int = 600) -> str:
    """Last n cleaned lines (the error is at the end of a CI log)."""
    return "\n".join(clean_lines(raw)[-n_lines:])
