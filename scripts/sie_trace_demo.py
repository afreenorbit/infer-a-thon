"""Show every SIE call Heisenhound makes for one real CI failure, live (no cache), as a terminal screenshot.

    python scripts/sie_trace_demo.py            # needs SIE_API_KEY (+ SIE_BASE_URL=https://api.superlinked.com for Serverless)

Writes docs/img/sie-trace.svg and bench/results/sie_trace/trace.txt. It runs the same code paths as the agent's
TRIAGE step and the CI-vs-local check (extract -> classify -> encode -> search -> score -> encode for the match),
wrapping the SIE client so each network call is logged with its endpoint, model, input size, output and latency.
"""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402
from rich.text import Text  # noqa: E402

from heisenhound import config  # noqa: E402
from heisenhound.agent import FlakeAgent  # noqa: E402
from heisenhound.config import Settings  # noqa: E402
from heisenhound.gitutil import ancestors  # noqa: E402
from heisenhound.history import FixIndex  # noqa: E402
from heisenhound.logparse import Failure, parse_log  # noqa: E402
from heisenhound.sie_layer import RealSIE  # noqa: E402
from heisenhound.signature import best_match  # noqa: E402

CASE_LOG = ROOT / "bench/logs/failed_worker.local.log"
CASE_TEST = "distributed/tests/test_actor.py::test_failed_worker"
REPORT = ROOT / "bench/results/serverless_e2e/failedworker_bge.json"
INDEX = ROOT / ".heisenhound/index_bge"
CHECKOUT = Path.home() / "heisenhound-work/wt/failed_worker"  # the pre-fix checkout the agent ran on
OUT_SVG = ROOT / "docs/img/sie-trace.svg"
OUT_TXT = ROOT / "bench/results/sie_trace/trace.txt"
FIELDS = {f.name for f in dataclasses.fields(Failure)}


def _text(item) -> str:
    return item["text"] if isinstance(item, dict) else item.text


class Tracer:
    """Wraps a SIEClient: same methods, logs every call."""

    def __init__(self, client):
        self._c, self.calls = client, []

    def _log(self, sdk_call, model, what, size, out, t0):
        self.calls.append({"sdk": sdk_call, "model": model, "what": what, "size": size, "out": out,
                           "ms": round(1000 * (time.perf_counter() - t0))})

    def extract(self, model, item, labels=None, **kw):
        t0 = time.perf_counter()
        res = self._c.extract(model, item, labels=labels, **kw)
        if res.get("entities"):
            top = sorted(res["entities"], key=lambda e: -float(e.get("score", 0)))[:4]
            out = ", ".join(f"{e['label']}={e['text'][:28]!r}" for e in top)
            what = "facts"
        else:
            top = sorted(res.get("classifications", []), key=lambda c: -float(c.get("score", 0)))[:3]
            out = ", ".join(f"{config.DESCRIPTION_TO_CAUSE.get(c['label'], c['label'])} {float(c['score']):.2f}" for c in top)
            what = "cause"
        self._log("client.extract", model, what, f"{len(_text(item))} chars, {len(labels or [])} labels", out, t0)
        return res

    def encode(self, model, items, **kw):
        t0 = time.perf_counter()
        res = self._c.encode(model, items, **kw)
        res_l = [res] if isinstance(res, dict) else res
        dim = len(res_l[0]["dense"])
        self._log("client.encode", model, "embed", f"{len(items)} text(s)", f"{len(res_l)} dense vector(s), dim {dim}", t0)
        return res

    def score(self, model, query, items, **kw):
        t0 = time.perf_counter()
        res = self._c.score(model, query, items, **kw)
        ranked = sorted(res["scores"], key=lambda s: -float(s["score"]))[:3]
        out = "top: " + ", ".join(f"#{s['item_id']}={float(s['score']):.3f}" for s in ranked)
        self._log("client.score", model, "rerank", f"1 query x {len(items)} docs", out, t0)
        return res

    def __getattr__(self, name):
        return getattr(self._c, name)


def to_failure(d: dict) -> Failure:
    d = {k: v for k, v in d.items() if k in FIELDS}
    d["frames"] = [tuple(x) for x in d.get("frames") or []]
    return Failure(**d)


def main() -> None:
    s = Settings.from_env()
    if not s.has_sie:
        sys.exit("set SIE_API_KEY (and SIE_BASE_URL=https://api.superlinked.com for Serverless)")
    from sie_sdk import SIEClient
    tracer = Tracer(SIEClient(base_url=s.sie_base_url or None, api_key=s.sie_api_key or None, timeout_s=900))
    sie = RealSIE(client=tracer, cache_path=Path(tempfile.mkdtemp()) / "nocache.sqlite")  # fresh cache: every call is live

    log = CASE_LOG.read_text(encoding="utf-8", errors="replace")
    failure = FlakeAgent._pick_failure(parse_log(log), CASE_TEST)
    key = failure.key_lines()
    steps = []  # (stage, python call, first tracer index)

    def step(stage, call, fn):
        n0 = len(tracer.calls)
        r = fn()
        steps.append((stage, call, n0, len(tracer.calls)))
        return r

    step("1 TRIAGE: extract facts", "sie.extract_facts(log section)", lambda: sie.extract_facts(failure.section or key))
    step("1 TRIAGE: classify cause", "sie.classify_cause(key lines)", lambda: sie.classify_cause(key))
    index = FixIndex.load(str(INDEX))
    query = f"{failure.signature_text()}\n{key}"
    hits = step("1 TRIAGE: similar past fixes", "FixIndex.search -> sie.embed + sie.rerank",
                lambda: index.search(query, sie, k=3, allowed=ancestors(str(CHECKOUT), "HEAD")))  # no future fixes
    rep = json.loads(REPORT.read_text(encoding="utf-8"))
    local = [to_failure(x) for x in rep["repro"]["failures"]]
    match = step("3 REPRODUCE: same failure as CI?", "signature.best_match -> sie.embed (CI vs local)",
                 lambda: best_match(failure, local, sie))

    con = Console(record=True, width=150, force_terminal=True, color_system="truecolor")
    con.print(Text(f"SIE live trace  |  endpoint {s.sie_base_url or 'default'}  |  test {CASE_TEST}", style="bold"))
    con.print(Text(f"CI log: {CASE_LOG.relative_to(ROOT).as_posix()}   |   no cache: every row below is a real network call", style="dim"))
    t = Table(show_lines=True, header_style="bold cyan")
    for col, w in (("pipeline step", 24), ("SIE call", 15), ("model", 32), ("input", 17), ("result", 44), ("ms", 5)):
        t.add_column(col, width=w, overflow="fold", justify="right" if col == "ms" else "left")
    for stage, _call, a, b in steps:
        for i, c in enumerate(tracer.calls[a:b]):
            t.add_row(stage if i == 0 else "", c["sdk"], c["model"], c["size"], c["out"], str(c["ms"]))
    con.print(t)
    con.print(Text("Retrieved past fixes (SIE encode -> kNN -> SIE score), only commits older than the checkout:", style="bold"))
    for h in hits:
        con.print(f"  {h.score:.3f}  #{h.fix.pr}  {h.fix.subject[:100]}")
    con.print(Text(f"CI-vs-local match: same={match.same}  {match.reason}", style="bold green" if match.same else "bold red"))
    con.print(Text(f"{len(tracer.calls)} SIE network calls, {sum(c['ms'] for c in tracer.calls)} ms total", style="dim"))

    OUT_SVG.parent.mkdir(parents=True, exist_ok=True)
    OUT_TXT.parent.mkdir(parents=True, exist_ok=True)
    OUT_TXT.write_text(con.export_text(clear=False), encoding="utf-8")
    con.save_svg(str(OUT_SVG), title="Heisenhound: every SIE call for one real CI failure")
    print(f"wrote {OUT_SVG} and {OUT_TXT}")


if __name__ == "__main__":
    main()
