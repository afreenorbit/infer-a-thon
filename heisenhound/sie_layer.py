"""Everything Heisenhound asks of SIE, behind one Protocol.

* `RealSIE`  — talks to SIE (Serverless or self-hosted) through `sie-sdk`, with an on-disk cache
  so repeated runs / benchmarks don't re-spend credits.
* `FakeSIE`  — deterministic offline stand-in (regex facts, keyword classifier, hashed
  bag-of-words embeddings, Jaccard rerank). Used by the unit tests and as the "keyword
  baseline" in the benchmark.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from . import config

MAX_EXTRACT_CHARS = 2000   # GLiNER/GLiClass context is small; keep the tail (error is at the end)
MAX_EMBED_CHARS = 6000
MAX_RERANK_CHARS = 1500
MIN_ENTITY_SCORE = 0.4
REDACT_CHUNK = 1500      # pii-redact context; chunks are cached independently
MIN_PII_SCORE = 0.5
EMBED_BATCH = 8         # small batches: bge-m3 on a CPU-only SIE is slow per batch


@dataclass(frozen=True)
class CauseScore:
    cause: str
    score: float


class SIEService(Protocol):
    calls: int

    def extract_facts(self, text: str) -> dict[str, list[str]]: ...
    def classify_cause(self, text: str) -> list[CauseScore]: ...
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...
    def rerank(self, query: str, docs: Sequence[str]) -> list[tuple[int, float]]: ...


def _tail(text: str, n: int) -> str:
    return text if len(text) <= n else text[-n:]


def _content_tail(text: str | None, n: int) -> str:
    """`_tail` that never returns only whitespace: '' for blank text; if the last n chars are all
    whitespace, the tail of the right-stripped text. Same as `_tail` otherwise (cache keys unchanged)."""
    if not text or not text.strip():
        return ""
    clipped = _tail(text, n)
    return clipped if clipped.strip() else _tail(text.rstrip(), n)


def _normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        m = m[None, :]
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


# --------------------------------------------------------------------------------------------
# Disk cache
# --------------------------------------------------------------------------------------------

class DiskCache:
    """Tiny sqlite key→json cache keyed by (kind, model, payload hash)."""

    def __init__(self, path: str | Path | None):
        self.db = None
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            try:
                self.db = sqlite3.connect(str(path))
                self.db.execute("CREATE TABLE IF NOT EXISTS c (k TEXT PRIMARY KEY, v TEXT)")
            except sqlite3.DatabaseError as e:
                raise sqlite3.DatabaseError(
                    f"SIE cache {path} is unreadable ({e}). Delete it to start a fresh cache "
                    f"(cached SIE results will then be fetched again).") from e

    @staticmethod
    def key(*parts: object) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def get(self, k: str):
        if not self.db:
            return None
        row = self.db.execute("SELECT v FROM c WHERE k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, k: str, v) -> None:
        if self.db:
            self.db.execute("INSERT OR REPLACE INTO c VALUES (?,?)", (k, json.dumps(v)))
            self.db.commit()


# --------------------------------------------------------------------------------------------
# Real SIE
# --------------------------------------------------------------------------------------------

class RealSIE:
    """SIE via sie-sdk. `calls` counts network calls (cache hits are free and not counted)."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 cache_path: str | Path | None = f"{config.STATE_DIR}/cache/sie.sqlite",
                 timeout_s: float = 1800, client=None):
        if client is None:
            from sie_sdk import SIEClient
            client = SIEClient(base_url=base_url or None, api_key=api_key or None, timeout_s=timeout_s)
        self.client = client
        # Models are overridable from env, e.g. small ones for a CPU-only self-hosted SIE.
        env = os.environ.get
        self.extract_model = env("SIE_EXTRACT_MODEL", config.EXTRACT_MODEL)
        self.classify_model = env("SIE_CLASSIFY_MODEL", config.CLASSIFY_MODEL)
        self.embed_model = env("SIE_EMBED_MODEL", config.EMBED_MODEL)
        self.rerank_model = env("SIE_RERANK_MODEL", config.RERANK_MODEL)
        self.judge_model = env("SIE_JUDGE_MODEL", config.JUDGE_MODEL)
        self.redact_model = env("SIE_REDACT_MODEL", config.REDACT_MODEL)
        self.cache = DiskCache(cache_path)
        self.calls = 0
        self.cache_hits = 0
        self.seconds = 0.0

    def _cached(self, key: str, fn):
        hit = self.cache.get(key)
        if hit is not None:
            self.cache_hits += 1
            return hit
        t = time.perf_counter()
        value = fn()
        self.seconds += time.perf_counter() - t
        self.calls += 1
        self.cache.put(key, value)
        return value

    @staticmethod
    def _item(text: str, **kw):
        from sie_sdk.types import Item
        return Item(text=text, **kw)

    def extract_facts(self, text: str) -> dict[str, list[str]]:
        text = _content_tail(text, MAX_EXTRACT_CHARS)
        if not text:
            return {}  # SIE rejects empty items

        def call():
            res = self.client.extract(self.extract_model, self._item(text), labels=config.FACT_LABELS)
            return [[e["label"], e["text"], float(e.get("score", 1.0))] for e in res.get("entities", [])
                    if e.get("label") and isinstance(e.get("text"), str)]  # skip malformed rows

        ents = self._cached(DiskCache.key("extract", self.extract_model, config.FACT_LABELS, text), call)
        facts: dict[str, list[str]] = {}
        for label, value, score in ents:
            if score >= MIN_ENTITY_SCORE and value.strip() not in facts.get(label, []):
                facts.setdefault(label, []).append(value.strip())
        return facts

    def classify_cause(self, text: str) -> list[CauseScore]:
        text = _content_tail(text, MAX_EXTRACT_CHARS)
        if not text:
            return []  # SIE rejects empty items (RequestError); callers treat [] as "no cause"
        labels = list(config.CAUSE_LABELS.values())

        def call():
            res = self.client.extract(self.classify_model, self._item(text), labels=labels)
            return [[c["label"], float(c.get("score", 0.0))] for c in res.get("classifications", [])
                    if c.get("label")]  # skip malformed rows

        rows = self._cached(DiskCache.key("classify", self.classify_model, labels, text), call)
        out = [CauseScore(config.DESCRIPTION_TO_CAUSE.get(lbl, lbl), s) for lbl, s in rows]
        return sorted(out, key=lambda c: -c.score)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """Unit vectors, one row per text. Blank texts are not sent to SIE and get a zero row
        (similarity 0 to everything); a batch of only blank texts raises ValueError."""
        if not texts:
            return np.zeros((0, 0), np.float32)
        texts = [_content_tail(t, MAX_EMBED_CHARS) for t in texts]
        if not any(texts):
            raise ValueError(f"embed: all {len(texts)} texts are empty or whitespace")
        out: list[list[float] | None] = [None] * len(texts)
        keys = [DiskCache.key("embed", self.embed_model, t) for t in texts]
        missing = []
        for i, k in enumerate(keys):
            if not texts[i]:
                continue  # filled with zeros below
            hit = self.cache.get(k)
            if hit is not None:
                out[i] = hit
                self.cache_hits += 1
            else:
                missing.append(i)
        for start in range(0, len(missing), EMBED_BATCH):
            idx = missing[start:start + EMBED_BATCH]
            t = time.perf_counter()
            res = self.client.encode(self.embed_model, [self._item(texts[i]) for i in idx])
            self.seconds += time.perf_counter() - t
            self.calls += 1
            if isinstance(res, dict):
                res = [res]
            if len(res) != len(idx):
                raise ValueError(f"embed: SIE returned {len(res)} vectors for {len(idx)} texts")
            for i, r in zip(idx, res):
                vec = np.asarray(r["dense"], dtype=np.float32).tolist()
                out[i] = vec
                self.cache.put(keys[i], vec)
        dim = len(next(v for v in out if v is not None))
        out = [v if v is not None else [0.0] * dim for v in out]
        return _normalize(np.array(out, dtype=np.float32))

    def rerank(self, query: str, docs: Sequence[str]) -> list[tuple[int, float]]:
        if not docs:
            return []
        docs = [(d or "")[:MAX_RERANK_CHARS] for d in docs]
        sendable = [i for i, d in enumerate(docs) if d.strip()]
        if not query or not query.strip() or not sendable:
            return [(i, 0.0) for i in range(len(docs))]  # nothing to rank; SIE rejects empty items
        query = _tail(query, MAX_RERANK_CHARS)

        def call():  # blank docs are not sent; items keep their original index as id
            items = [self._item(docs[i], id=str(i)) for i in sendable]
            res = self.client.score(self.rerank_model, self._item(query), items)
            return [[int(s["item_id"]), float(s["score"])] for s in res["scores"]]

        rows = self._cached(DiskCache.key("rerank", self.rerank_model, query, list(docs)), call)
        scored = dict((int(i), float(s)) for i, s in rows)
        scored.update({i: 0.0 for i in range(len(docs)) if i not in sendable})
        return sorted(scored.items(), key=lambda x: -x[1])


    def judge(self, system: str, user: str) -> str:
        """One answer from the SIE-hosted judge LLM (chat_completions, temperature 0, cached)."""
        def call():
            res = self.client.chat_completions(
                self.judge_model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_tokens=400, temperature=0, read_timeout_s=180,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}})
            choice = (res["choices"] if isinstance(res, dict) else res.choices)[0]
            msg = choice["message"] if isinstance(choice, dict) else choice.message
            return (msg["content"] if isinstance(msg, dict) else msg.content) or ""

        return self._cached(DiskCache.key("judge", self.judge_model, system, user), call)

    def pii_spans(self, text: str) -> list[tuple[int, int, str]]:
        """(start, end, label) of secrets/PII found by SIE's redaction model, chunked, cached."""
        out: list[tuple[int, int, str]] = []
        for off in range(0, len(text or ""), REDACT_CHUNK):
            chunk = text[off:off + REDACT_CHUNK]
            if not chunk.strip():
                continue

            def call(chunk=chunk):
                res = self.client.extract(self.redact_model, self._item(chunk), labels=config.REDACT_LABELS)
                return [[int(e["start"]), int(e["end"]), e["label"], float(e.get("score", 1.0))]
                        for e in res.get("entities", []) if e.get("label") and e.get("end") is not None]

            ents = self._cached(DiskCache.key("pii", self.redact_model, config.REDACT_LABELS, chunk), call)
            out += [(off + s, off + e, lbl) for s, e, lbl, sc in ents if sc >= MIN_PII_SCORE]
        return out


# --------------------------------------------------------------------------------------------
# Fake SIE (offline, deterministic)
# --------------------------------------------------------------------------------------------

# Matched as whole tokens (so "slow" does not fire on `slowinc`, nor "task"/"state" on `TaskState`);
# a trailing "*" marks an explicit stem ("leak*" matches "leaked"). See `keyword_pattern`.
CAUSE_KEYWORDS: dict[str, list[str]] = {
    "timing": ["timeout", "timed out", "sleep", "deadline", "slow", "wait", "time window", "elapsed", "too long"],
    "concurrency": ["race", "thread", "lock", "concurrent", "interleav*", "deadlock", "task", "state", "transition"],
    "test_order": ["global", "leftover", "order", "previous test", "pollut*", "config.set", "singleton", "cache"],
    "resource_leak": ["leak*", "unclosed", "resourcewarning", "check_thread_leak", "check_process_leak",
                      "file descriptor", "still running", "not closed", "dangling"],
    "network": ["address already in use", "connection refused", "commclosederror", "port", "socket",
                "stream is closed", "errno 98", "errno 111", "connect", "comm"],
    "environment": ["cpu", "cores", "memory", "windows", "macos", "linux", "platform", "nthreads", "ci machine"],
    "nondeterminism": ["random", "seed", "order of", "set(", "dict order", "hash", "shuffle", "sorted", "nondetermin*"],
}

TOKEN_RE = re.compile(r"[a-z_][a-z0-9_]+")
_WORD = "a-z0-9_"


def keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Whole-token regex for a lowercase keyword. Word-character edges must sit on token boundaries;
    a trailing '*' leaves the right edge open (stem). Punctuation edges ("set(") need no boundary."""
    stem = keyword.endswith("*")
    body = keyword.rstrip("*")
    left = rf"(?<![{_WORD}])" if re.match(rf"[{_WORD}]", body) else ""
    right = "" if stem or not re.match(rf"[{_WORD}]", body[-1]) else rf"(?![{_WORD}])"
    return re.compile(left + re.escape(body) + right)


KEYWORD_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    cause: [keyword_pattern(k) for k in kws] for cause, kws in CAUSE_KEYWORDS.items()}


def _tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


class FakeSIE:
    """Deterministic offline stand-in for SIE."""

    dim = 512

    def __init__(self):
        self.calls = 0
        self.seconds = 0.0

    def extract_facts(self, text: str) -> dict[str, list[str]]:
        self.calls += 1
        text = _tail(text or "", MAX_EXTRACT_CHARS * 4)
        facts: dict[str, list[str]] = {}

        def add(label: str, values):
            for v in values:
                v = v.strip()
                if v and v not in facts.setdefault(label, []):
                    facts[label].append(v)

        add("exception type", re.findall(r"\b([A-Z]\w*(?:Error|Exception|Timeout))\b", text))
        add("error message", re.findall(r"\b[A-Z]\w*(?:Error|Exception):\s*([^\n]{3,120})", text))
        add("test name", re.findall(r"\b(test_\w+)", text))
        add("timeout value", re.findall(r"\b(\d+(?:\.\d+)?\s?s)\b", text))
        add("port number", re.findall(r"(?<=:)(\d{4,5})\b(?!\.)", text))
        add("function name", re.findall(r"\bin (\w+)\b", text))
        add("file path", re.findall(r"([\w./\\-]+\.py)\b", text))
        return {k: v for k, v in facts.items() if v}

    def classify_cause(self, text: str) -> list[CauseScore]:
        self.calls += 1
        low = (text or "").lower()
        # presence, not frequency: each keyword counts at most once per text
        raw = {c: sum(1 for p in pats if p.search(low)) for c, pats in KEYWORD_PATTERNS.items()}
        total = sum(raw.values()) or 1
        order = list(config.CAUSE_LABELS)
        scores = [CauseScore(c, raw[c] / total) for c in order]
        return sorted(scores, key=lambda s: (-s.score, order.index(s.cause)))

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        self.calls += 1
        m = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            for tok in _tokens(t or ""):
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                m[i, h % self.dim] += 1.0 if (h >> 64) & 1 else -1.0
                m[i, (h >> 8) % self.dim] += 0.5
        return _normalize(m)

    def rerank(self, query: str, docs: Sequence[str]) -> list[tuple[int, float]]:
        self.calls += 1
        q = set(_tokens(query or ""))
        scored = []
        for i, d in enumerate(docs):
            dt = set(_tokens(d or ""))
            scored.append((i, len(q & dt) / (len(q | dt) or 1)))
        return sorted(scored, key=lambda x: (-x[1], x[0]))


def make_sie(settings: config.Settings | None = None, offline: bool = False) -> SIEService:
    """RealSIE if a key/URL is configured (and not `offline`), else FakeSIE."""
    settings = settings or config.Settings.from_env()
    if settings.has_sie and not offline:
        return RealSIE(base_url=settings.sie_base_url, api_key=settings.sie_api_key)
    return FakeSIE()


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    a, b = _normalize(a)[0], _normalize(b)[0]
    return float(np.dot(a, b))
