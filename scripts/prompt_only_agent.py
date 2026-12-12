"""Prompt-only baseline: Claude as a plain coding agent, following dask's own flaky-test skill.

    python scripts/prompt_only_agent.py --repo <worktree> --test <nodeid> --log <ci.log> --out <dir> [--max-usd 5]

Same model and effort as Heisenhound (claude-opus-5-5, medium). The agent gets the maintainers' prompt
(`.agents/skills/shakedown-flaky-test/SKILL.md`, PR #9319), the same CI log and test id Heisenhound got, and
three tools: run a shell command in the worktree, read a file, edit a file. None of Heisenhound's checks are in
the loop: no reproducer gate, no CI-signature match, no patch policy, no SIE reviewer, no human gate. The only
guard is a short deny-list so it cannot push, open PRs or delete files on this machine.

Its final `git diff` is judged afterwards, by code only, with scripts/judge_fix.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from heisenhound.config import Settings  # noqa: E402
from heisenhound.llm import CLAUDE_PRICES  # noqa: E402

DENY = [
    (r"\bgit\s+push\b", "pushing is not allowed in this experiment"),
    (r"\bgh\b", "the GitHub CLI is not available here"),
    (r"\bgit\s+(reset\s+--hard|clean|checkout\s+--\s|switch|branch\s+-D|rebase|commit)\b", "git history/branch changes are not allowed here; just edit files"),
    (r"\brm\s+-rf\b|\bRemove-Item\b.*-Recurse|\brmdir\b|\bdel\s+/s\b", "recursive deletes are not allowed"),
    (r"curl\b.*\|\s*(sh|bash)|iwr\b.*\|\s*iex|Invoke-Expression", "downloading and running scripts is not allowed"),
]

TOOLS = [
    {
        "name": "run_command",
        "description": "Run one PowerShell command in the repository root (Windows). Returns exit code and the last ~12k characters of output.",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout_s": {"type": "integer", "description": "default 900, max 1800"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file (path relative to the repository root), optionally a line range.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
            "required": ["path"],
        },
    },
    {
        "name": "edit_file",
        "description": "Replace exactly one occurrence of old_str with new_str in a file (path relative to the repository root).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "old_str": {"type": "string"}, "new_str": {"type": "string"}},
            "required": ["path", "old_str", "new_str"],
        },
    },
]


def skill_text(repo: Path) -> str:
    sha = subprocess.run(["git", "-C", str(repo), "log", "--all", "--format=%H", "-1", "--", ".agents/skills/shakedown-flaky-test/SKILL.md"],
                         capture_output=True, text=True).stdout.strip()
    if not sha:
        raise SystemExit("SKILL.md not found in the repo history")
    return subprocess.run(["git", "-C", str(repo), "show", f"{sha}:.agents/skills/shakedown-flaky-test/SKILL.md"],
                          capture_output=True, text=True, encoding="utf-8").stdout


def inside(repo: Path, rel: str) -> Path:
    p = (repo / rel).resolve()
    if repo.resolve() not in [p, *p.parents]:
        raise ValueError(f"path outside the repository: {rel}")
    return p


def run_tool(repo: Path, python: str, name: str, args: dict) -> str:
    try:
        if name == "run_command":
            cmd = args["command"]
            for rx, why in DENY:
                if re.search(rx, cmd, re.I):
                    return f"REFUSED: {why}"
            timeout = min(int(args.get("timeout_s") or 900), 1800)
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PATH": str(Path(python).parent) + os.pathsep + os.environ["PATH"]}
            t0 = time.time()
            p = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], cwd=repo, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            try:
                out, _ = p.communicate(timeout=timeout)
                code = p.returncode
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)  # only this command's tree
                out, _ = p.communicate()
                out, code = (out or "") + f"\nTIMEOUT after {timeout}s", -1
            return f"exit code {code} · {time.time() - t0:.0f}s\n{(out or '')[-12000:]}"
        if name == "read_file":
            lines = inside(repo, args["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
            a = max(1, int(args.get("start_line") or 1))
            b = min(len(lines), int(args.get("end_line") or len(lines)))
            body = "\n".join(f"{i}: {lines[i - 1]}" for i in range(a, b + 1))
            return body[-20000:] if body else "(empty)"
        if name == "edit_file":
            p = inside(repo, args["path"])
            text = p.read_text(encoding="utf-8")
            n = text.count(args["old_str"])
            if n != 1:
                return f"ERROR: old_str found {n} times (must be exactly 1)"
            p.write_text(text.replace(args["old_str"], args["new_str"]), encoding="utf-8", newline="")
            return "edited"
    except Exception as e:  # noqa: BLE001 - tool errors go back to the model
        return f"ERROR: {type(e).__name__}: {e}"
    return f"ERROR: unknown tool {name}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--test", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--max-turns", type=int, default=40)
    a = ap.parse_args()

    os.chdir(ROOT)
    s = Settings.from_env()
    import anthropic
    client = anthropic.Anthropic(api_key=s.claude_api_key, base_url="https://api.anthropic.com", max_retries=4, timeout=900)
    repo, out = Path(a.repo), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    python = s.target_python

    system = (
        skill_text(repo)
        + "\n\n## Local setup for this session (overrides the commands above)\n"
        "- Windows, PowerShell. There is no `pixi`. Run tests with: "
        f"`python -m pytest <selector> --runslow -p no:cacheprovider` (python is {python}, already on PATH; "
        "pytest-repeat is installed, so `--count N` works).\n"
        "- `gh` and GitHub Actions are NOT available, so Step 5 (CI torture) is impossible. If you cannot reproduce "
        "locally, say so and stop.\n"
        "- Do not commit, push, switch branches or open PRs. Just edit files; the user reviews the working-tree diff.\n"
        "- When you are done, reply with a short summary of what you changed and why, and no further tool calls."
    )
    ci_log = Path(a.log).read_text(encoding="utf-8", errors="replace")
    user = (f"Please debug and fix the flaky test `{a.test}`.\n\nHere is a failed CI log (pasted):\n\n```\n{ci_log[-15000:]}\n```")
    messages = [{"role": "user", "content": [{"type": "text", "text": user}]}]
    p_in, p_out, p_cr, p_cw = CLAUDE_PRICES["claude-opus-5-5"]
    cost, tokens, transcript = 0.0, 0, []
    t0 = time.time()
    final, stop = "", "max_turns"
    for turn in range(1, a.max_turns + 1):
        if cost >= a.max_usd:
            stop = "budget"
            break
        # cache everything up to the latest message
        for m in messages:
            for blk in m["content"] if isinstance(m["content"], list) else []:
                blk.pop("cache_control", None)
        messages[-1]["content"][-1]["cache_control"] = {"type": "ephemeral"}
        resp = client.beta.messages.create(
            model="claude-opus-5-5", max_tokens=16000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS, messages=messages, output_config={"effort": "medium"},
        )
        u = resp.usage
        cr = getattr(u, "cache_read_input_tokens", 0) or 0
        cw = getattr(u, "cache_creation_input_tokens", 0) or 0
        cost += (u.input_tokens * p_in + u.output_tokens * p_out + cr * p_cr + cw * p_cw) / 1e6
        tokens += u.input_tokens + cr + cw + u.output_tokens
        content = [b.model_dump(exclude_none=True) for b in resp.content]
        messages.append({"role": "assistant", "content": content})
        texts = [b.text for b in resp.content if b.type == "text"]
        calls = [b for b in resp.content if b.type == "tool_use"]
        print(f"turn {turn:2d} · ${cost:.2f} · {len(calls)} tool call(s)" + (f" · {texts[-1][:140]!r}" if texts else ""), flush=True)
        transcript.append({"turn": turn, "text": texts, "tools": [{"name": c.name, "input": c.input} for c in calls], "cost": round(cost, 4)})
        if not calls:
            final, stop = "\n".join(texts), resp.stop_reason
            break
        results = []
        for c in calls:
            res = run_tool(repo, python, c.name, c.input)
            shown = c.input.get("command") or c.input.get("path")
            print(f"    {c.name}: {str(shown)[:150]}  ->  {res.splitlines()[0][:100] if res else ''}", flush=True)
            transcript[-1].setdefault("results", []).append(res[-3000:])
            results.append({"type": "tool_result", "tool_use_id": c.id, "content": res})
        messages.append({"role": "user", "content": results})

    diff = subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True, text=True, encoding="utf-8").stdout
    (out / "agent_fix.diff").write_text(diff, encoding="utf-8", newline="\n")
    (out / "transcript.json").write_text(json.dumps(transcript, indent=1), encoding="utf-8")
    summary = {"test": a.test, "model": "claude-opus-5-5", "effort": "medium", "stop": stop, "turns": len(transcript),
               "cost_usd": round(cost, 4), "tokens": tokens, "seconds": round(time.time() - t0), "final_message": final,
               "diff_lines": len(diff.splitlines())}
    (out / "agent_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "final_message"}, indent=1))
    print("\nFINAL MESSAGE:\n" + final)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
