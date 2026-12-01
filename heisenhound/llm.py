"""The LLM "brain": an OpenAI-compatible client, a scripted fake, and the prompts.

Any endpoint that speaks `/chat/completions` works (OpenAI, Gemini's OpenAI endpoint,
OpenRouter, Ollama, vLLM, ...).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx


class LLMError(RuntimeError):
    pass


class LLM(Protocol):
    prompt_tokens: int
    completion_tokens: int
    calls: int

    def complete(self, system: str, user: str) -> str: ...


@dataclass
class OpenAICompatLLM:
    base_url: str
    api_key: str
    model: str
    temperature: float = 0.2
    timeout_s: float = 300
    max_retries: int = 6
    retry_boost: int = 0  # set by the agent: attempt number - 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    def complete(self, system: str, user: str) -> str:
        url = self.base_url.rstrip("/") + "/chat/completions"
        temp = min(1.0, self.temperature + 0.25 * self.retry_boost)  # vary retries
        payload = {"model": self.model, "temperature": temp,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        last = None
        for attempt in range(self.max_retries):
            try:
                r = httpx.post(url, json=payload, headers=headers, timeout=self.timeout_s)
                if r.status_code in (429, 500, 502, 503, 504):
                    last = LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
                    try:  # rate limits (e.g. Groq free tier) say how long to wait
                        wait = float(r.headers.get("retry-after", ""))
                    except ValueError:
                        wait = 2 ** attempt * 5
                    time.sleep(min(max(wait, 1.0), 90))
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"HTTP {r.status_code}: {r.text[:500]}")
                data = r.json()
                usage = data.get("usage") or {}
                self.prompt_tokens += int(usage.get("prompt_tokens", 0))
                self.completion_tokens += int(usage.get("completion_tokens", 0))
                self.calls += 1
                return data["choices"][0]["message"]["content"] or ""
            except httpx.HTTPError as e:
                last = LLMError(str(e))
                time.sleep(2 ** attempt)
        raise last or LLMError("LLM call failed")


@dataclass
class ScriptedLLM:
    """Returns canned answers in order; records every prompt. For tests and replays."""
    answers: list[str]
    prompts: list[tuple[str, str]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    def complete(self, system: str, user: str) -> str:
        if not self.answers:
            raise LLMError("ScriptedLLM ran out of answers")
        self.prompts.append((system, user))
        answer = self.answers.pop(0)
        self.calls += 1
        self.prompt_tokens += estimate_tokens(system + user)
        self.completion_tokens += estimate_tokens(answer)
        return answer


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def make_llm(settings) -> LLM:
    if not settings.has_llm:
        raise LLMError("No LLM configured: set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in .env")
    return OpenAICompatLLM(settings.llm_base_url, settings.llm_api_key, settings.llm_model)


FENCE_RE = re.compile(r"```(?:diff|patch|udiff)?[ \t]*\n(.*?)```", re.S)


def fenced_blocks(text: str) -> list[tuple[str, str]]:
    """[(lang, body)] for every ``` fenced block, scanning line by line."""
    blocks, lang, buf = [], None, []
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if lang is None and stripped.startswith("```"):
            lang, buf = stripped[3:].strip().lower(), []
        elif lang is not None and stripped == "```":
            blocks.append((lang, "\n".join(buf) + "\n"))
            lang = None
        elif lang is not None:
            buf.append(line)
    return blocks


def extract_diff(text: str) -> str:
    """The first fenced ```diff block; or a bare unified diff; or ''."""
    for lang, body in fenced_blocks(text):
        if lang in ("", "diff", "patch", "udiff") and ("+++ " in body or "@@" in body):
            return body
    idx = text.find("--- a/")
    if idx == -1:
        idx = text.find("diff --git")
    if idx != -1 and "+++ " in text[idx:]:
        body = text[idx:]
        return body if body.endswith("\n") else body + "\n"
    return ""


def explanation(text: str) -> str:
    """The prose part of an answer (outside the diff), trimmed."""
    prose = re.sub(r"```.*?```", "", text, flags=re.S).strip()
    return "\n".join(prose.splitlines()[:6])


# ------------------------------------------------------------------------------------------
# Prompts
# ------------------------------------------------------------------------------------------

SYSTEM = """\
You are a senior engineer on a large async Python codebase, specialised in flaky tests.
Reply with exactly ONE unified diff in a ```diff fenced block (paths relative to the repo root,
`--- a/<path>` / `+++ b/<path>` headers, correct @@ hunks with 3 lines of context copied exactly
from the source shown — do NOT copy the line-number gutter), followed by 2-4 lines explaining it.
Hard rules (patches breaking them are refused automatically by a policy check):
- never add pytest skip/skipif/xfail/flaky markers, pytest.skip()/xfail(), or reruns;
- never delete a test or remove/weaken an assert;
- never replace or stub the code under test (rebinding imported names is refused);
- keep the change minimal (under ~60 changed lines)."""

REPRODUCER_TASK = """\
TASK: write a REPRODUCER patch. It must force the suspected bad interleaving so the test fails
EVERY time with the SAME error as in CI. Typical tools: inject `await asyncio.sleep(...)` or
`time.sleep(...)` at the racy point, shrink a timeout, raise/lower nthreads or worker counts,
pre-bind a port, run a polluting step first, patch a function with monkeypatch to be slow.
Put the change in the test file or test helpers (not library code) whenever possible.
The reproducer may ONLY INSERT lines (it is refused if it changes or removes any existing line):
it must perturb timing/ordering so the ORIGINAL test code hits the race - not create a different bug
(e.g. do not close/cancel objects the test still uses).
Never replace or stub the code under test (e.g. `run_job = fake`) - such patches are refused.
Tag EVERY added line with the comment `# heisenhound-repro`."""

FIX_TASK = """\
TASK: write the FIX. The reproducer above is currently applied and makes the test fail every time.
Fix the real cause so the test passes EVEN WITH the reproducer applied (and without it).
Do NOT modify, remove, or reuse the context of lines tagged `# heisenhound-repro` — keep your
hunks away from them. Prefer waiting on a condition/event over sleeping, deterministic ordering
over relying on timing, and fixing library races in library code."""

CLASSIFY_TASK = """\
Classify the most likely root cause of this flaky test failure. Answer with exactly one key
from this list and nothing else: {keys}

{descriptions}

CI failure:
{log}"""


def section(title: str, body: str) -> str:
    body = body.strip()
    return f"## {title}\n{body}\n" if body else ""
