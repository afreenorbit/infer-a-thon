"""Experiment R: past-fix retrieval WITHOUT SIE (BM25) vs WITH SIE (dense / rerank / hybrid).

The original bench only compared SIE-dense with SIE-dense+rerank. This adds the no-SIE baseline a judge
will ask about (BM25, the classic lexical search) and two query types (log only, log + pre-fix test source).
Same no-leakage rule as `bench.eval_retrieval`: only fixes that are ancestors of the pre-fix commit.

usage: python scripts/exp_retrieval.py [--index .heisenhound/index_bge] [--out bench/results_experiments]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heisenhound import config  # noqa: E402
from heisenhound.bench import load_cases  # noqa: E402
from heisenhound.gitutil import ancestors, git  # noqa: E402
from heisenhound.history import FixIndex  # noqa: E402
from heisenhound.sie_layer import make_sie  # noqa: E402

TOK = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")


def toks(text: str) -> list[str]:
    out = []
    for t in TOK.findall(text):
        t = t.lower()
        out.append(t)
        out.extend(p for p in t.split("_") if len(p) > 2 and p != t)  # test_steal_x -> steal, ...
    return out


class BM25:
    def __init__(self, docs: list[str], k1=1.5, b=0.75):
        self.docs = [Counter(toks(d)) for d in docs]
        self.len = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: str) -> np.ndarray:
        q = Counter(toks(query))
        s = np.zeros(len(self.docs))
        for i, d in enumerate(self.docs):
            for t in q:
                if t in d:
                    tf = d[t]
                    s[i] += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


def rrf(*rankings: list[int], k: int = 60) -> list[int]:
    score: dict[int, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0) + 1 / (k + pos + 1)
    return sorted(score, key=lambda i: -score[i])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="bench/cases.yaml")
    ap.add_argument("--index", default=".heisenhound/index_bge")
    ap.add_argument("--repo", default=None)
    ap.add_argument("--out", default="bench/results_experiments")
    ap.add_argument("--candidates", type=int, default=20)
    a = ap.parse_args()
    config.load_dotenv()
    settings = config.Settings.from_env()
    repo = a.repo or settings.target_repo
    sie = make_sie(settings)
    index = FixIndex.load(a.index)
    docs = [f.doc_text() for f in index.fixes]
    bm25 = BM25(docs)
    cases = [c for c in load_cases(a.cases) if c.failure_text() and c.parent_sha and c.fix_sha]
    print(f"{len(cases)} cases, {len(index.fixes)} past fixes, SIE embed={getattr(sie, 'embed_model', '?')} "
          f"rerank={getattr(sie, 'rerank_model', '?')}", flush=True)

    methods = ["BM25 (no SIE)", "SIE dense", "SIE dense + rerank", "BM25+SIE dense (RRF)",
               "BM25+SIE dense (RRF) + SIE rerank", "BM25 + SIE rerank"]
    rows = []
    for qtype in ("log", "log+source"):
        for c in cases:
            query = c.query_text() if qtype == "log" else c.context_text(repo)
            allowed = ancestors(repo, c.parent_sha)
            fix_files = set(git(repo, "show", "--name-only", "--format=", c.fix_sha).split())
            targets = fix_files | {c.nodeid.split("::")[0]}
            ok = [i for i, f in enumerate(index.fixes) if f.sha in allowed and f.sha != c.fix_sha]
            if not ok:
                continue
            relevant = {i for i in ok if set(index.fixes[i].files) & targets}
            qv = sie.embed([query])[0]
            dense = sorted(ok, key=lambda i: -float(index.vectors[i] @ qv))
            bs = bm25.scores(query)
            lex = sorted(ok, key=lambda i: -bs[i])
            hyb = rrf(lex, dense)

            def rerank(order):
                cand = order[:a.candidates]
                ranked = sie.rerank(query, [docs[i] for i in cand])
                return [cand[j] for j, _ in ranked] + order[a.candidates:]

            ranks = {methods[0]: lex, methods[1]: dense, methods[2]: rerank(dense), methods[3]: hyb,
                     methods[4]: rerank(hyb), methods[5]: rerank(lex)}
            row = {"case": c.id, "query": qtype, "candidates": len(ok), "relevant": len(relevant)}
            for m, order in ranks.items():
                first = next((p for p, i in enumerate(order) if i in relevant), None)
                row[m] = first  # 0-based rank of first relevant fix, None if none
            rows.append(row)
            print(qtype, c.id, {m: row[m] for m in methods}, flush=True)

    summary = {}
    for qtype in ("log", "log+source"):
        rs = [r for r in rows if r["query"] == qtype and r["relevant"]]
        summary[qtype] = {"n": len(rs)}
        for m in methods:
            ranks_ = [r[m] for r in rs]
            summary[qtype][m] = {
                "hit@1": sum(x is not None and x < 1 for x in ranks_) / len(rs),
                "hit@3": sum(x is not None and x < 3 for x in ranks_) / len(rs),
                "hit@5": sum(x is not None and x < 5 for x in ranks_) / len(rs),
                "mrr@10": sum(1 / (x + 1) for x in ranks_ if x is not None and x < 10) / len(rs),
            }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "retrieval.json").write_text(json.dumps({"summary": summary, "rows": rows,
                                                    "embed_model": getattr(sie, "embed_model", ""),
                                                    "rerank_model": getattr(sie, "rerank_model", "")}, indent=1))
    lines = ["| query | method | Hit@1 | Hit@3 | Hit@5 | MRR@10 |", "|---|---|---|---|---|---|"]
    for qtype, s in summary.items():
        for m in methods:
            v = s[m]
            lines.append(f"| {qtype} (n={s['n']}) | {m} | {v['hit@1']:.0%} | {v['hit@3']:.0%} | {v['hit@5']:.0%} | {v['mrr@10']:.2f} |")
    print("\n".join(lines))
    (out / "retrieval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
