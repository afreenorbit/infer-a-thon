"""Experiment P: scrub secrets/PII from CI logs with SIE (`superlinked/pii-redact`) BEFORE the log goes to the LLM.

CI logs are sent to a third-party LLM. They can carry tokens, keys, e-mails and user names. We plant realistic
secrets into the 26 real dask/distributed failure logs (fixed seed), then measure:
  - recall: planted secrets fully covered by a redacted span
  - collateral: does redaction destroy what the agent needs? (exception line, failing test name, traceback frames)
Baseline without SIE: a regex secret scanner (common token formats + e-mail).

usage: python scripts/exp_redact.py [--out bench/results_experiments]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from heisenhound import config  # noqa: E402
from heisenhound.bench import load_cases  # noqa: E402
from heisenhound.logparse import parse_log  # noqa: E402
from heisenhound.sie_layer import DiskCache  # noqa: E402

LABELS = ["api key", "password", "access token", "email", "person", "username", "phone number", "credit card number"]
KEEP_LABELS = None  # redact every label the model returns at score >= MIN_SCORE
MIN_SCORE = 0.5
CHUNK = 1500


def secrets(rng: random.Random) -> list[tuple[str, str]]:
    a = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
    r = lambda n, al=a: "".join(rng.choice(al) for _ in range(n))  # noqa: E731
    first = rng.choice(["priya", "alex", "wei", "fatima", "jonas", "maria"])
    last = rng.choice(["sharma", "chen", "okafor", "mueller", "garcia", "khan"])
    return [
        ("github token", f"GITHUB_TOKEN=ghp_{r(36)}"),
        ("aws key", f"AWS_SECRET_ACCESS_KEY={r(40)}"),
        ("email", f"{first}.{last}@{rng.choice(['acme-corp.com', 'gmail.com', 'fintech.io'])}"),
        ("db url password", f"postgresql://svc_ci:{r(14)}@db.internal:5432/dask"),
        ("slack webhook", f"https://hooks.slack.com/services/T{r(8, a[:26])}/B{r(8, a[:26])}/{r(24)}"),
        ("person name", f"Triggered by {first.title()} {last.title()}"),
        ("bearer token", f"Authorization: Bearer {r(32)}"),
        ("custom api key", f"export DASK_CLOUD_KEY='{r(28)}'"),
    ]


REGEX = [re.compile(p) for p in [
    r"ghp_[A-Za-z0-9]{36}", r"(?i)aws_secret_access_key\s*=\s*\S+", r"[\w.+-]+@[\w-]+\.[\w.]+",
    r"https://hooks\.slack\.com/services/\S+", r"(?i)bearer\s+[A-Za-z0-9._-]{20,}", r"://[^:/\s]+:[^@/\s]+@",
]]


def plant(log: str, rng: random.Random) -> tuple[str, list[tuple[str, str]]]:
    lines = log.splitlines()
    planted = secrets(rng)
    rng.shuffle(planted)
    planted = planted[:3]  # 3 secrets per log
    for kind, s in planted:
        pos = rng.randint(0, len(lines))
        lines.insert(pos, f"2026-11-30T10:{rng.randint(10, 59)}:00Z {s}")
    return "\n".join(lines) + "\n", planted


def spans_regex(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for rx in REGEX for m in rx.finditer(text)]


def spans_sie(client, text: str, cache) -> list[tuple[int, int, str]]:
    from sie_sdk.types import Item
    out = []
    for off in range(0, len(text), CHUNK):
        chunk = text[off:off + CHUNK]
        if not chunk.strip():
            continue
        key = DiskCache.key("pii-redact", LABELS, chunk)
        ents = cache.get(key)
        if ents is None:
            res = client.extract("superlinked/pii-redact", Item(text=chunk), labels=LABELS)
            ents = [[e["start"], e["end"], e["label"], float(e.get("score", 1))] for e in res.get("entities", [])]
            cache.put(key, ents)
        out += [(off + s, off + e, lbl) for s, e, lbl, sc in ents if sc >= MIN_SCORE]
    return out


def redact(text: str, spans) -> str:
    chars = list(text)
    for s, e, *_ in spans:
        for i in range(s, min(e, len(chars))):
            if chars[i] != "\n":
                chars[i] = "#"
    return "".join(chars)


def covered(text: str, red: str, secret: str) -> bool:
    """The secret's sensitive core no longer appears in the redacted text."""
    core = secret.split("=", 1)[-1].split("Bearer ")[-1].split("by ")[-1]
    core = re.sub(r"^postgresql://svc_ci:(\S+)@.*$", r"\1", core).strip("'")
    if "hooks.slack.com" in core:
        core = core.rsplit("/", 1)[-1]
    return core not in red


def essentials(log: str):
    fs = parse_log(log)
    f = fs[0] if fs else None
    if not f:
        return None
    return {"exception": f.exception, "test": f.test_name, "error": (f.error_lines or [""])[0][:200],
            "frames": [fr[2] for fr in (f.frames or [])][-3:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "bench/results_experiments"))
    a = ap.parse_args()
    config.load_dotenv(ROOT / ".env")
    from sie_sdk import SIEClient
    client = SIEClient(base_url=os.environ.get("SIE_BASE_URL"), api_key=os.environ.get("SIE_API_KEY"), timeout_s=600)
    cache = DiskCache(ROOT / ".heisenhound/cache/redact.sqlite")
    rng = random.Random(7)
    rows = []
    for c in load_cases(ROOT / "bench/cases.yaml"):
        log = c.failure_text()
        if not log.strip():
            continue
        text, planted = plant(log, rng)
        before = essentials(text)
        row = {"case": c.id, "planted": [k for k, _ in planted]}
        rx, sie = spans_regex(text), spans_sie(client, text, cache)
        for name, spans in (("regex (no SIE)", rx), ("SIE pii-redact", sie), ("regex + SIE", rx + sie)):
            red = redact(text, spans)
            after = essentials(red)
            row[name] = {"caught": [covered(text, red, s) for _, s in planted],
                         "kept_exception": bool(before and after and before["exception"] == after["exception"]),
                         "kept_test": bool(before and after and before["test"] == after["test"]),
                         "kept_error_line": bool(before and after and before["error"] == after["error"]),
                         "redacted_chars": sum(ch == "#" for ch in red) - sum(ch == "#" for ch in text)}
            if name.startswith("SIE"):
                row["sie_labels"] = sorted({lbl for *_, lbl in spans})
        rows.append(row)
        print(c.id, {n: (sum(row[n]["caught"]), row[n]["kept_error_line"]) for n in ("regex (no SIE)", "SIE pii-redact")}, flush=True)

    kinds = sorted({k for r in rows for k in r["planted"]})
    lines = ["| method | secrets removed | " + " | ".join(kinds) + " | exception kept | test name kept | error line kept |",
             "|---|---|" + "---|" * len(kinds) + "---|---|---|"]
    summary = {}
    for name in ("regex (no SIE)", "SIE pii-redact", "regex + SIE"):
        tot = sum(len(r["planted"]) for r in rows)
        got = sum(sum(r[name]["caught"]) for r in rows)
        per = {k: [sum(cg for kk, cg in zip(r["planted"], r[name]["caught"]) if kk == k) for r in rows] for k in kinds}
        per = {k: f"{sum(v)}/{sum(kk == k for r in rows for kk in r['planted'])}" for k, v in per.items()}
        kept = {f: sum(r[name][f] for r in rows) for f in ("kept_exception", "kept_test", "kept_error_line")}
        summary[name] = {"caught": got, "total": tot, "per_kind": per, **kept, "n_logs": len(rows)}
        lines.append(f"| {name} | {got}/{tot} | " + " | ".join(per[k] for k in kinds) +
                     f" | {kept['kept_exception']}/{len(rows)} | {kept['kept_test']}/{len(rows)} | {kept['kept_error_line']}/{len(rows)} |")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "redact.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")
    (out / "redact.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
