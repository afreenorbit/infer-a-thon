"""Settings (from env / .env) and the SIE model + label configuration."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

# --- SIE models (change here if a model is missing from your SIE deployment) ---
EXTRACT_MODEL = "fastino/gliner2-large-v1"
CLASSIFY_MODEL = "knowledgator/gliclass-large-v3.0"
EMBED_MODEL = "BAAI/bge-m3"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
GUARD_MODEL = "Qwen/Qwen3Guard-Gen-4B"
JUDGE_MODEL = "Qwen/Qwen3.5-4B"          # SIE-hosted LLM that reviews fixes for cheating (chat_completions)
REDACT_MODEL = "superlinked/pii-redact"  # SIE model that finds secrets/PII in CI logs before they reach the LLM
REDACT_LABELS = ["api key", "password", "access token", "email", "person", "username", "phone number",
                 "credit card number"]

# Entity labels for GLiNER fact extraction.
FACT_LABELS = [
    "exception type",
    "error message",
    "test name",
    "timeout value",
    "port number",
    "function name",
    "file path",
]

# Cause taxonomy. GLiClass zero-shot accuracy drops when labels overlap, so we pass
# descriptive, mutually distinct sentences and map them back to short keys.
CAUSE_LABELS: dict[str, str] = {
    "timing": "timing race: the test depends on something finishing within a time window or a sleep",
    "concurrency": "concurrency race between threads, tasks, or processes changing shared state",
    "test_order": "test order dependence: leftover global state from another test",
    "resource_leak": "resource leak: unclosed sockets, files, threads or processes from earlier work",
    "network": "network or port problem: connection refused, address in use, comm closed",
    "environment": "environment dependent: CPU count, OS, memory limits, or slow CI machines",
    "nondeterminism": "unordered or random data: set or dict ordering, random seeds, hashing",
}
DESCRIPTION_TO_CAUSE = {v: k for k, v in CAUSE_LABELS.items()}

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
SIE_LLM_BASE_URL = "https://api.superlinked.com/v1"  # LLM_PROVIDER=sie
SIE_LLM_DEFAULT_MODEL = "Qwen/Qwen3.8-27B-FP8"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"

STATE_DIR = ".heisenhound"
REPRO_TAG = "# heisenhound-repro"
BRANCH_PREFIX = "heisenhound/"


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env loader (no extra dependency). Existing env vars win."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if value and key not in os.environ:
            os.environ[key] = value


@dataclass
class Settings:
    sie_api_key: str = ""
    sie_base_url: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4.1"
    target_repo: str = "../distributed"
    target_python: str = "python"
    pytest_extra_args: list[str] = field(default_factory=lambda: ["--runslow"])
    claude_api_key: str = ""
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "medium"
    max_usd: float = 10.0

    @property
    def has_sie(self) -> bool:
        return bool(self.sie_api_key or self.sie_base_url)

    @property
    def has_llm(self) -> bool:
        return bool(self.claude_api_key or (self.llm_api_key and self.llm_base_url))

    @classmethod
    def from_env(cls, dotenv: str | Path | None = ".env") -> "Settings":
        if dotenv:
            load_dotenv(dotenv)
        e = os.environ.get
        llm_base, llm_key, llm_model = e("LLM_BASE_URL", ""), e("LLM_API_KEY", ""), e("LLM_MODEL", "")
        provider = e("LLM_PROVIDER", "")
        if provider == "sie":
            # SIE-hosted LLM over SIE's OpenAI-compatible endpoint, authenticated with SIE_API_KEY.
            # Ignores LLM_BASE_URL / LLM_MODEL, which usually still point at OpenAI in .env.
            llm_key = e("SIE_API_KEY", "")
            llm_base = e("SIE_LLM_BASE_URL", SIE_LLM_BASE_URL)
            llm_model = e("SIE_LLM_MODEL", SIE_LLM_DEFAULT_MODEL)
        elif not llm_key and e("GROQ_API_KEY"):  # Groq shortcut: OpenAI-compatible endpoint
            llm_key = e("GROQ_API_KEY", "")
            llm_base = llm_base or GROQ_BASE_URL
            llm_model = llm_model or GROQ_DEFAULT_MODEL
        return cls(
            sie_api_key=e("SIE_API_KEY", ""),
            sie_base_url=e("SIE_BASE_URL", ""),
            llm_base_url=llm_base or "https://api.openai.com/v1",
            llm_api_key=llm_key,
            llm_model=llm_model or "gpt-4.1",
            target_repo=e("TARGET_REPO", "../distributed"),
            target_python=e("TARGET_PYTHON", "python"),
            pytest_extra_args=shlex.split(e("PYTEST_EXTRA_ARGS", "--runslow")),
            # Claude (official anthropic SDK) wins over the OpenAI-compatible endpoint when set.
            # LLM_PROVIDER=openai forces the other one.
            claude_api_key="" if provider in ("openai", "sie") else e("CLAUDE_API_KEY", ""),
            claude_model=e("CLAUDE_MODEL", "claude-opus-5-5"),
            claude_effort=e("CLAUDE_EFFORT", "medium"),
            max_usd=float(e("HH_MAX_USD", "10")),
        )
