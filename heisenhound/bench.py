"""Benchmark harness — the measured numbers.

- triage    (10b): top-1 / top-3 cause accuracy vs hand labels — SIE GLiClass vs keyword baseline
                   (FakeSIE) [vs LLM-from-raw-log with --llm-baseline]; with cost (ms, calls, tokens).
- retrieval (10c): for each case, search the past-fix index restricted to ancestors of the case's
                   parent commit (no leakage). Hit@3 = a retrieved fix touches the same test file
                   or a source file the real fix touched. Dense-only vs dense+rerank.
- e2e       (10d): full agent on reproducible cases, with vs without SIE (auto-approve, no commit).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from .config import CAUSE_LABELS, Settings
from .logparse import Failure, parse_log, tail, traceback_clues

# `key_lines()` of a failure parsed from a bare fragment has no test id: "FAILED  - msg" / "FAILED".
_NO_NODEID_RE = re.compile(r"^(FAILED|ERROR)(  - |(?=\n)|$)")
MAX_CLUES = 25


def _clip_head_tail(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    keep = max(limit // 2 - 12, 1)
    return text[:keep] + "\n... [clipped] ...\n" + text[-keep:]


def _matched_failure(case: "Case") -> Failure | None:
    """Return the parsed Failure matching this case's test name, or the first parsed failure."""
    raw = case.failure_text()
    if not raw:
        return None
    fails = parse_log(raw)
    if not fails:
        return None
    name = case.nodeid.split("::")[-1].split("[")[0]
    for f in fails:
        if f.test_name == name:
            return f
    return fails[0]


@dataclass
class Case:
    id: str
    nodeid: str
    cause: str
    pr: int | None = None
    fix_sha: str = ""
    parent_sha: str = ""
    failure_log: str = ""        # path relative to the cases file
    failure_source: str = ""     # where the failure text came from (issue url, CI run, local run)
    reproducible_here: bool = False
    notes: str = ""
    base_dir: str = field(default=".", repr=False)

    def failure_text(self) -> str:
        if not self.failure_log:
            return ""
        p = Path(self.base_dir) / self.failure_log
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""

    def query_text(self) -> str:
        """The same text the agent would classify: key lines of the parsed failure."""
        raw = self.failure_text()
        fails = parse_log(raw)
        name = self.nodeid.split("::")[-1].split("[")[0]
        for f in fails:
            if f.test_name == name:
                return f.key_lines()
        return fails[0].key_lines() if fails else tail(raw, 60)

    def clue_text(self) -> str:
        """`query_text()` plus what it drops, for keyword matching. `query_text()` itself stays
        unchanged because it is the SIE cache key for zero-shot and kNN.
        - the case's nodeid when the parsed failure has none (pasted fragments),
        - a CLUES: block of `>` source lines, Python-style frames + code lines, chained exceptions."""
        text = self.query_text()
        if self.nodeid:
            m = _NO_NODEID_RE.match(text)
            if m:
                sep = " - " if m.group(2) else ""
                text = f"{m.group(1)} {self.nodeid}{sep}{text[m.end():]}"
            elif not text.startswith(("FAILED ", "ERROR ")):
                text = f"FAILED {self.nodeid}\n{text}"
        extra = [c for c in traceback_clues(self.failure_text()) if c.strip() not in text]
        if extra:
            text += "\nCLUES:\n" + "\n".join(extra[-MAX_CLUES:])
        return text

    def test_source(self, repo: str | Path | None) -> str:
        """Source of the failing test at the pre-fix commit (what a maintainer reads next to the log).
        Never the fix: `parent_sha` is the commit *before* the fix."""
        if not repo or not self.parent_sha or "::" not in self.nodeid:
            return ""
        return source_at(repo, self.parent_sha, self.nodeid.split("::")[0],
                         self.nodeid.split("::")[-1].split("[")[0])

    def context_text(self, repo: str | Path | None, max_src: int = 2500) -> str:
        """Build rich clue text: key error lines + exact failing/suspended line + pre-fix test source."""
        parts = [self.query_text()]
        matched = _matched_failure(self)
        clue_lines: list[str] = []
        if matched and matched.failing_line:
            clue_lines.append(f"FAILING LINE: {matched.failing_line}")
        if matched and matched.suspended_line and matched.suspended_line != matched.failing_line:
            clue_lines.append(f"SUSPENDED LINE: {matched.suspended_line}")
        if clue_lines:
            parts.append("\n".join(clue_lines))
        src = self.test_source(repo)
        if src:
            parts.append("TEST SOURCE:\n" + _clip_head_tail(src, max_src))
        return "\n\n".join(parts)


def source_at(repo: str | Path, sha: str, path: str, func: str) -> str:
    """`func`'s source (with decorators) in `path` at commit `sha`, via `git show`; '' if missing."""
    import ast
    from .gitutil import git
    try:
        text = git(repo, "show", f"{sha}:{path}")
        tree = ast.parse(text)
    except Exception:
        return ""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            start = min([d.lineno for d in node.decorator_list] + [node.lineno])
            return "\n".join(text.splitlines()[start - 1:node.end_lineno or node.lineno])
    return ""


def load_cases(path: str | Path) -> list[Case]:
    path = Path(path)
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    known = set(Case.__dataclass_fields__)
    return [Case(**{k: v for k, v in r.items() if k in known}, base_dir=str(path.parent)) for r in rows]


# ------------------------------------------------------------------------------------------
# 10b triage accuracy
# ------------------------------------------------------------------------------------------

Classifier = Callable[[str], list[str]]       # text -> ranked cause keys
CaseClassifier = Callable[[Case], list[str]]  # case -> ranked cause keys (what eval_triage calls)


def on_text(fn: Classifier, text_of: Callable[[Case], str] = Case.query_text) -> CaseClassifier:
    """Adapt a text-only classifier to the case interface."""
    return lambda case: fn(text_of(case))


def sie_classifier(sie) -> Classifier:
    return lambda text: [c.cause for c in sie.classify_cause(text)]


def knn_classifier(sie, cases: list[Case], k: int = 5, text_of: Callable[[Case], str] | None = None
                   ) -> CaseClassifier:
    """SIE embeddings + similarity-weighted vote among the k most similar *other* labelled failures.
    Leave-one-out is keyed by `case.id`, so two cases with identical text still see each other
    (and never themselves). Learns the repo's own failure vocabulary instead of relying on
    zero-shot label descriptions."""
    import numpy as np
    labelled = [c for c in cases if c.cause in CAUSE_LABELS and c.failure_text()]
    text_of = text_of or Case.query_text
    texts = [text_of(c) for c in labelled]
    index = {c.id: i for i, c in enumerate(labelled)}
    vecs = sie.embed(texts) if texts else np.zeros((0, 1))

    def classify(case: Case) -> list[str]:
        own = index.get(case.id, -1)
        q = vecs[own] if own >= 0 else sie.embed([text_of(case)])[0]
        sims = vecs @ q
        order = [i for i in np.argsort(-sims) if i != own][:k]  # leave one out
        votes: dict[str, float] = {}
        for i in order:
            votes[labelled[i].cause] = votes.get(labelled[i].cause, 0.0) + max(float(sims[i]), 0.0)
        cause_order = {c: idx for idx, c in enumerate(CAUSE_LABELS)}
        ranked = sorted(votes, key=lambda c: (-votes[c], cause_order.get(c, len(cause_order))))
        return ranked + [c for c in CAUSE_LABELS if c not in ranked]
    return classify


def fused_classifier(*classifiers: CaseClassifier, weights: tuple[float, ...] | None = None
                     ) -> CaseClassifier:
    """Reciprocal-rank fusion of several ranked classifiers; each one gets the same case."""
    weights = weights or (1.0,) * len(classifiers)

    def classify(case: Case) -> list[str]:
        score: dict[str, float] = {}
        for fn, w in zip(classifiers, weights):
            for r, c in enumerate(fn(case)):
                score[c] = score.get(c, 0.0) + w / (r + 2)
        return sorted(score, key=lambda c: -score[c])
    return classify


def llm_context_classifier(llm, cases: list[Case], repo) -> CaseClassifier:
    """LLM sees the failure *and* the test source, and ranks three causes. Keyed by `case.id`, so
    cases with identical query text each get their own context."""
    from .agent import llm_rank_causes
    by_id = {c.id: c for c in cases}
    return lambda case: llm_rank_causes(llm, by_id.get(case.id, case).context_text(repo))


def llm_classifier(llm) -> Classifier:
    from .agent import llm_classify
    return lambda text: [llm_classify(llm, text)]


def eval_triage(cases: list[Case], classifiers: dict[str, tuple[CaseClassifier, object]]) -> dict:
    """classifiers: name -> (fn(case) -> ranked causes, cost_object_with_calls/tokens or None).
    Wrap text-only classifiers with `on_text`."""
    labelled = [c for c in cases if c.cause in CAUSE_LABELS and c.failure_text()]
    rows, summary = [], {}
    for name, (fn, cost_obj) in classifiers.items():
        top1 = top3 = 0
        t0 = time.perf_counter()
        tok0 = _tokens(cost_obj)
        for c in labelled:
            ranked = fn(c)
            hit1, hit3 = ranked[:1] == [c.cause], c.cause in ranked[:3]
            top1 += hit1
            top3 += hit3
            rows.append({"classifier": name, "case": c.id, "label": c.cause, "predicted": ranked[:3],
                         "top1": hit1, "top3": hit3})
        n = len(labelled) or 1
        summary[name] = {"n": len(labelled), "top1": round(top1 / n, 3), "top3": round(top3 / n, 3),
                         "ms_per_case": round(1000 * (time.perf_counter() - t0) / n, 1),
                         "llm_tokens": _tokens(cost_obj) - tok0}
    majority = _majority(labelled)
    summary["majority_class"] = {"n": len(labelled), "label": majority[0], "top1": majority[1]}
    return {"summary": summary, "rows": rows}


def _tokens(obj) -> int:
    return (getattr(obj, "prompt_tokens", 0) + getattr(obj, "completion_tokens", 0)) if obj else 0


def _majority(cases: list[Case]) -> tuple[str, float]:
    if not cases:
        return "-", 0.0
    counts: dict[str, int] = {}
    for c in cases:
        counts[c.cause] = counts.get(c.cause, 0) + 1
    label = max(counts, key=counts.get)
    return label, round(counts[label] / len(cases), 3)


# ------------------------------------------------------------------------------------------
# 10c retrieval
# ------------------------------------------------------------------------------------------

def eval_retrieval(cases: list[Case], index, sie, repo: str | Path, k: int = 3) -> dict:
    from .gitutil import ancestors, git
    rows = []
    for c in cases:
        text = c.failure_text()
        if not (text and c.parent_sha and c.fix_sha):
            continue
        allowed = ancestors(repo, c.parent_sha)
        fix_files = set(git(repo, "show", "--name-only", "--format=", c.fix_sha).split())
        test_file = c.nodeid.split("::")[0]
        targets = fix_files | {test_file}
        query = c.query_text()
        row = {"case": c.id, "candidates": sum(f.sha in allowed for f in index.fixes)}
        for mode, rerank in (("dense", False), ("dense+rerank", True)):
            hits = index.search(query, sie, k=k, rerank=rerank, allowed=allowed)
            leaked = any(h.fix.sha == c.fix_sha for h in hits)
            hit = any(set(h.fix.files) & targets for h in hits)
            row[mode] = {"hit": hit, "leak": leaked, "retrieved": [h.fix.subject[:80] for h in hits]}
        rows.append(row)
    n = len(rows) or 1
    summary = {m: {"n": len(rows), "hit@3": round(sum(r[m]["hit"] for r in rows) / n, 3),
                   "leaks": sum(r[m]["leak"] for r in rows)} for m in ("dense", "dense+rerank")}
    return {"summary": summary, "rows": rows}


# ------------------------------------------------------------------------------------------
# 10d end-to-end
# ------------------------------------------------------------------------------------------

AgentFactory = Callable[[Case, bool], object]  # (case, use_sie) -> FlakeAgent


def checkout_case(repo: str | Path, case: Case) -> str:
    """Put the repo on case/<id> at the parent (pre-fix) commit. Returns the previous branch."""
    from .gitutil import current_branch, git, is_clean
    if not is_clean(repo):
        raise RuntimeError(f"{repo} has uncommitted changes")
    prev = current_branch(repo)
    if case.parent_sha:
        branch = f"case/{case.id}"
        if git(repo, "branch", "--list", branch).strip():
            git(repo, "switch", "-q", branch)
        else:
            git(repo, "switch", "-q", "-c", branch, case.parent_sha)
    return prev


def eval_e2e(cases: list[Case], repo: str | Path, factory: AgentFactory,
             modes: tuple[bool, ...] = (False, True)) -> dict:
    from .gitutil import git
    rows = []
    for c in cases:
        if not c.reproducible_here:
            continue
        for use_sie in modes:
            prev = checkout_case(repo, c)
            try:
                agent = factory(c, use_sie)
                r = agent.run(c.failure_text(), c.nodeid)
            finally:
                git(repo, "switch", "-q", prev)
            repro_attempts = sum(a.stage == "repro" for a in r.attempts)
            fix_attempts = sum(a.stage == "fix" for a in r.attempts)
            caught = sum(a.outcome == "wrong_signature" for a in r.attempts)
            rows.append({"case": c.id, "use_sie": use_sie, "status": r.status, "llm_tokens": r.llm_tokens,
                         "llm_calls": r.llm_calls, "sie_calls": r.sie_calls, "repro_attempts": repro_attempts,
                         "fix_attempts": fix_attempts, "seconds": r.seconds, "false_repro_caught": caught,
                         "blocked": len(r.blocked), "repro": r.repro, "fix_with_repro": r.fix_with_repro,
                         "fix_without_repro": r.fix_without_repro})
    summary = {}
    for use_sie in modes:
        rs = [r for r in rows if r["use_sie"] == use_sie]
        n = len(rs) or 1
        summary["with_sie" if use_sie else "without_sie"] = {
            "cases": len(rs),
            "verified_fixes": sum(r["status"] == "approved" for r in rs),
            "llm_tokens_per_case": round(sum(r["llm_tokens"] for r in rs) / n),
            "repro_attempts_per_case": round(sum(r["repro_attempts"] for r in rs) / n, 2),
            "fix_attempts_per_case": round(sum(r["fix_attempts"] for r in rs) / n, 2),
            "seconds_per_case": round(sum(r["seconds"] for r in rs) / n, 1),
            "false_repro_caught": sum(r["false_repro_caught"] for r in rs),
        }
    return {"summary": summary, "rows": rows}


# ------------------------------------------------------------------------------------------
# summary
# ------------------------------------------------------------------------------------------

def write_summary(results: dict, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, res in results.items():
        (out / f"{name}.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    lines = ["# Heisenhound benchmark summary", ""]
    if "triage" in results:
        s = results["triage"]["summary"]
        lines += ["## 10b. Cause classification (top-k accuracy vs hand labels)", "",
                  "| classifier | n | top-1 | top-3 | ms / case | LLM tokens |", "|---|---|---|---|---|---|"]
        for name, v in s.items():
            if name == "majority_class":
                continue
            lines.append(f"| {name} | {v['n']} | {v['top1']:.0%} | {v['top3']:.0%} | {v['ms_per_case']} | {v['llm_tokens']} |")
        m = s.get("majority_class")
        if m:
            lines.append(f"| always `{m['label']}` (majority) | {m['n']} | {m['top1']:.0%} | — | 0 | 0 |")
        lines.append("")
    if "retrieval" in results:
        s = results["retrieval"]["summary"]
        lines += ["## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)", "",
                  "| retrieval | n | Hit@3 (same test file / touched file) | leaks |", "|---|---|---|---|"]
        lines += [f"| {m} | {v['n']} | {v['hit@3']:.0%} | {v['leaks']} |" for m, v in s.items()]
        lines.append("")
    if "e2e" in results:
        s = results["e2e"]["summary"]
        cols = list(s)
        lines += ["## 10d. End-to-end, with vs without SIE", "", "| metric | " + " | ".join(cols) + " |",
                  "|---|" + "---|" * len(cols)]
        for metric in ("cases", "verified_fixes", "llm_tokens_per_case", "repro_attempts_per_case",
                       "fix_attempts_per_case", "seconds_per_case", "false_repro_caught"):
            lines.append(f"| {metric} | " + " | ".join(str(s[c][metric]) for c in cols) + " |")
        lines.append("")
        lines += ["| case | SIE | status | repro | fix w/ repro | fix w/o repro | tokens |", "|---|---|---|---|---|---|---|"]
        for r in results["e2e"]["rows"]:
            fmt = lambda d: f"{d['failed'] + d['errors']}/{d['count']}" if d else "—"
            lines.append(f"| {r['case']} | {'yes' if r['use_sie'] else 'no'} | {r['status']} | {fmt(r['repro'])} | "
                         f"{fmt(r['fix_with_repro'])} | {fmt(r['fix_without_repro'])} | {r['llm_tokens']} |")
        lines.append("")
    p = out / "SUMMARY.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def main(cases_path, mode="triage", out="bench/results", offline=False, index_dir=".heisenhound/index",
         repo=None, only=None, runs=30, llm_baseline=False, console=None):
    from .sie_layer import FakeSIE, make_sie
    say = console.print if console else print
    settings = Settings.from_env()
    cases = load_cases(cases_path)
    if only:
        cases = [c for c in cases if c.id in only.split(",")]
    repo = repo or settings.target_repo
    sie = make_sie(settings, offline=offline)
    results = {}
    existing = Path(out)
    if mode in ("triage", "all"):
        # Keywords read clue_text() (query_text + nodeid + traceback clues); SIE rows keep query_text().
        keywords = on_text(sie_classifier(FakeSIE()), text_of=Case.clue_text)
        classifiers = {f"SIE ({type(sie).__name__})": (on_text(sie_classifier(sie)), None),
                       f"SIE kNN ({type(sie).__name__})": (knn_classifier(sie, cases), None),
                       "keyword baseline": (keywords, None)}
        ctx = (lambda c: c.context_text(repo))
        knn_ctx = knn_classifier(sie, cases, text_of=ctx)
        classifiers[f"SIE kNN log+test source ({type(sie).__name__})"] = (knn_ctx, None)
        classifiers["SIE kNN log+source + keywords (fusion)"] = (fused_classifier(knn_ctx, keywords), None)
        if llm_baseline and settings.has_llm:
            from .llm import make_llm
            llm = make_llm(settings)
            classifiers[f"LLM raw-log ({getattr(llm, 'model', settings.llm_model)})"] = (
                on_text(llm_classifier(llm)), llm)
            classifiers[f"LLM log+test source, ranked ({getattr(llm, 'model', settings.llm_model)})"] = (
                llm_context_classifier(llm, cases, repo), llm)
        results["triage"] = eval_triage(cases, classifiers)
        say(results["triage"]["summary"])
    if mode in ("retrieval", "all"):
        from .history import FixIndex
        index = FixIndex.load(index_dir)
        results["retrieval"] = eval_retrieval(cases, index, sie, repo)
        say(results["retrieval"]["summary"])
    if mode in ("e2e", "all"):
        from .agent import FlakeAgent, auto_approve
        from .history import FixIndex
        from .llm import make_llm
        from .policy import ActionLog
        from .runner import PytestRunner
        index = FixIndex.load(index_dir) if Path(index_dir, "fixes.jsonl").exists() else None

        def factory(case: Case, use_sie: bool):
            from .gitutil import ancestors
            return FlakeAgent(repo, sie, make_llm(settings),
                              PytestRunner(repo, settings.target_python, settings.pytest_extra_args),
                              index=index if use_sie else None, approver=auto_approve, runs=runs,
                              use_sie=use_sie, commit=False,
                              allowed_fixes=ancestors(repo, case.parent_sha) if case.parent_sha else None,
                              action_log=ActionLog(".heisenhound/actions.jsonl"))
        results["e2e"] = eval_e2e(cases, repo, factory)
        say(results["e2e"]["summary"])
    # keep previously computed sections in SUMMARY.md
    for name in ("triage", "retrieval", "e2e"):
        f = existing / f"{name}.json"
        if name not in results and f.exists():
            results[name] = json.loads(f.read_text(encoding="utf-8"))
    path = write_summary(results, out)
    say(f"wrote {path}")
    return results