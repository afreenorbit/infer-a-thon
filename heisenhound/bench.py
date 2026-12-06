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
DEFAULT_OUT = "bench/results"
# CSLS hub correction for the extra kNN rows in `main`. Chosen offline on cached bge-m3 query_text
# vectors by nested leave-one-out (k 5-13, power 1-32, m 5-8 all give 10/26 top-1, 22/26 top-3).
HUB_M = 5
KEYWORD_W = 0.35  # weight of the keyword voter in fusion rows (unchanged since the first kNN+keywords row)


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
        return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""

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
    """Cases from a YAML list of mappings. Raises ValueError naming the bad row."""
    from dataclasses import MISSING
    path = Path(path)
    rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected a list of cases, got {type(rows).__name__}")
    fields = Case.__dataclass_fields__
    known = set(fields) - {"base_dir"}
    required = [n for n, f in fields.items() if f.default is MISSING and f.default_factory is MISSING]
    cases: list[Case] = []
    first_row: dict[str, int] = {}
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise ValueError(f"{path}: row {i} must be a mapping, got {type(r).__name__}: {r!r:.80}")
        missing = [n for n in required if n not in r]
        if missing:
            raise ValueError(f"{path}: row {i} (id={r.get('id', '?')!r}) is missing {', '.join(missing)}")
        cid = "" if r["id"] is None else str(r["id"]).strip()  # YAML `id: 7` is an int
        if not cid:
            raise ValueError(f"{path}: row {i} has an empty id")
        if cid in first_row:  # kNN leave-one-out and --only are keyed by id
            raise ValueError(f"{path}: row {i} repeats id {cid!r} (first used in row {first_row[cid]})")
        first_row[cid] = i
        fields_in = {k: v for k, v in r.items() if k in known}
        fields_in["id"] = cid
        cases.append(Case(**fields_in, base_dir=str(path.parent)))
    return cases


# ------------------------------------------------------------------------------------------
# 10b triage accuracy
# ------------------------------------------------------------------------------------------

def _labelled(cases: list[Case]) -> list[Case]:
    """Cases with a known cause label and a failure log that isn't blank."""
    return [c for c in cases if c.cause in CAUSE_LABELS and c.failure_text().strip()]


Classifier = Callable[[str], list[str]]       # text -> ranked cause keys
CaseClassifier = Callable[[Case], list[str]]  # case -> ranked cause keys (what eval_triage calls)


def on_text(fn: Classifier, text_of: Callable[[Case], str] = Case.query_text) -> CaseClassifier:
    """Adapt a text-only classifier to the case interface."""
    return lambda case: fn(text_of(case))


def sie_classifier(sie) -> Classifier:
    return lambda text: [c.cause for c in sie.classify_cause(text)]


def keyword_classifier(fake=None) -> Classifier:
    """The bench's keyword baseline: FakeSIE keyword scores, but [] when no keyword matches, so
    "no signal" is a miss instead of the label-order default (timing first). FakeSIE itself still
    returns every label, which the agent relies on."""
    if fake is None:
        from .sie_layer import FakeSIE
        fake = FakeSIE()

    def classify(text: str) -> list[str]:
        scores = fake.classify_cause(text)
        return [s.cause for s in scores] if any(s.score > 0 for s in scores) else []
    return classify


def knn_classifier(sie, cases: list[Case], k: int = 5, text_of: Callable[[Case], str] | None = None,
                   power: float = 1.0, hub_correction: int | None = None) -> CaseClassifier:
    """SIE embeddings + similarity-weighted vote among the k most similar *other* labelled failures.
    Leave-one-out is keyed by `case.id`, so two cases with identical text still see each other
    (and never themselves). Learns the repo's own failure vocabulary instead of relying on
    zero-shot label descriptions.

    Each neighbour votes max(score, 0) ** `power`; score is cosine similarity, or with
    `hub_correction=m` the CSLS score `2*sim(q, j) - r(q) - r(j)`, where `r(x)` is the mean similarity
    of x to its m closest cases other than x and the held-out query. That demotes "hub" cases that
    are close to everything (short, generic failures). None = plain similarity (unchanged).

    Labels with positive votes come first; the rest are ordered by how often they occur among the
    other labelled cases (then `CAUSE_LABELS` order), so a label with no labelled case never takes a
    top-3 slot ahead of one that has cases.

    Offline, 26 cases, cached bge-m3 `query_text` vectors: k=5 gives 9/26 top-1, 18/26 top-3;
    k=5, hub_correction=5 gives 10/26, 22/26 (k 5-13, power 1-32 and m 5-8 all give the same; nested
    leave-one-out picks it). Read top-3 next to `prior_classifier`, which also gets 22/26 here."""
    import numpy as np
    if k < 1:
        raise ValueError(f"knn_classifier: k must be >= 1, got {k}")
    if not power > 0:
        raise ValueError(f"knn_classifier: power must be > 0, got {power}")
    if hub_correction is not None and hub_correction < 1:
        raise ValueError(f"knn_classifier: hub_correction must be >= 1 or None, got {hub_correction}")
    labelled = _labelled(cases)
    if not labelled:  # nothing to vote with: default label order, no SIE calls
        return lambda case: list(CAUSE_LABELS)
    text_of = text_of or Case.query_text
    texts = [text_of(c) for c in labelled]
    index = {c.id: i for i, c in enumerate(labelled)}
    vecs = sie.embed(texts)
    cause_order = {c: idx for idx, c in enumerate(CAUSE_LABELS)}
    sim_mat = np.asarray(vecs @ vecs.T, dtype=np.float64)

    def mean_top(rows: np.ndarray, m: int) -> np.ndarray:
        """Row-wise mean of the m largest finite entries (-inf marks excluded cells); 0 if none."""
        top = -np.sort(-rows, axis=1)[:, :m]
        ok = np.isfinite(top)
        n = ok.sum(axis=1)
        return np.where(n > 0, np.where(ok, top, 0.0).sum(axis=1) / np.maximum(n, 1), 0.0)

    def hub_scores(raw: np.ndarray, own: int) -> np.ndarray:
        excl = sim_mat.copy()
        np.fill_diagonal(excl, -np.inf)  # a case is not its own neighbour
        q_row = raw.copy()
        if own >= 0:
            excl[:, own] = -np.inf  # the held-out query must not shape anyone's r(j)
            q_row[own] = -np.inf
        r = mean_top(excl, hub_correction)
        r_q = float(mean_top(q_row[None, :], hub_correction)[0])
        return 2.0 * raw - r_q - r

    def classify(case: Case) -> list[str]:
        own = index.get(case.id, -1)
        q = vecs[own] if own >= 0 else sie.embed([text_of(case)])[0]
        raw = np.asarray(vecs @ q, dtype=np.float64)
        scores = hub_scores(raw, own) if hub_correction is not None else raw
        # stable: equal scores keep case order, so the k-th neighbour is reproducible
        order = [i for i in np.argsort(-scores, kind="stable") if i != own][:k]  # leave one out
        # Divide by the best positive score before the power: every label's total shrinks by the same
        # factor, so the ranking is unchanged, but small scores (CSLS is often ~0.01) can't underflow
        # to 0.0 at a large power and silently drop a voted label into the frequency fill.
        top = max((float(scores[i]) for i in order), default=0.0)
        scale = top if top > 0 else 1.0
        votes: dict[str, float] = {}
        for i in order:
            votes[labelled[i].cause] = (votes.get(labelled[i].cause, 0.0)
                                        + (max(float(scores[i]), 0.0) / scale) ** power)
        ranked = sorted((c for c in votes if votes[c] > 0),
                        key=lambda c: (-votes[c], cause_order.get(c, len(cause_order))))
        freq: dict[str, int] = {}
        for i, c in enumerate(labelled):
            if i != own:
                freq[c.cause] = freq.get(c.cause, 0) + 1
        filler = sorted((c for c in CAUSE_LABELS if c not in ranked),
                        key=lambda c: (-freq.get(c, 0), cause_order.get(c, len(cause_order))))
        return ranked + filler
    return classify


def prior_classifier(cases: list[Case]) -> CaseClassifier:
    """No-SIE baseline: rank causes by how often they occur among the *other* labelled cases
    (leave-one-out by `case.id`; ties in `CAUSE_LABELS` order). Any classifier's top-3 should be read
    against this: on a set dominated by 3 labels, always guessing those 3 already scores well."""
    labelled = _labelled(cases)
    cause_order = {c: i for i, c in enumerate(CAUSE_LABELS)}
    counts: dict[str, int] = {}
    for c in labelled:
        counts[c.cause] = counts.get(c.cause, 0) + 1
    ids = {c.id for c in labelled}

    def classify(case: Case) -> list[str]:
        own = case.cause if case.id in ids else None
        freq = {c: n - (c == own) for c, n in counts.items()}
        return sorted(CAUSE_LABELS, key=lambda c: (-freq.get(c, 0), cause_order[c]))
    return classify


def fused_classifier(*classifiers: CaseClassifier, weights: tuple[float, ...] | None = None
                     ) -> CaseClassifier:
    """Reciprocal-rank fusion: each classifier adds w / (rank + 2) per label, counting a label at most
    once per output (its first position). Equal scores are common (two mirrored rankings tie exactly)
    and are broken by the first classifier's rank; labels it doesn't rank follow in the order the
    later classifiers first list them."""
    if weights is None:
        weights = (1.0,) * len(classifiers)
    if len(weights) != len(classifiers):
        raise ValueError(f"fused_classifier: {len(weights)} weights for {len(classifiers)} classifiers")

    def classify(case: Case) -> list[str]:
        score: dict[str, float] = {}
        first_seen: dict[str, int] = {}  # first classifier's rank, then later classifiers' order
        for fn, w in zip(classifiers, weights):
            for r, c in enumerate(dict.fromkeys(fn(case) or [])):  # None counts as "no ranking"
                score[c] = score.get(c, 0.0) + w / (r + 2)
                first_seen.setdefault(c, len(first_seen))
        return sorted(score, key=lambda c: (-score[c], first_seen[c]))
    return classify


def llm_context_classifier(llm, cases: list[Case], repo, decisive: bool = False) -> CaseClassifier:
    """LLM sees the failure *and* the test source, and ranks three causes. Keyed by `case.id`, so
    cases with identical query text each get their own context."""
    from .agent import llm_rank_causes
    by_id = {c.id: c for c in cases}
    return lambda case: llm_rank_causes(llm, by_id.get(case.id, case).context_text(repo), decisive=decisive)

def sie_then_llm_classifier(llm, shortlister: CaseClassifier, cases: list[Case], repo, compact: bool,
                            n_short: int = 3, decisive: bool = False) -> CaseClassifier:
    """SIE kNN shortlists the causes, then the LLM ranks them. compact=True shows the LLM only the key failure
    lines (query_text), not the whole log + test source, so it uses far fewer tokens. decisive=True uses the
    root-cause-over-symptom prompt (`agent.DECISIVE_GUIDE`)."""
    from .agent import llm_pick_from_shortlist
    by_id = {c.id: c for c in cases}

    def classify(case: Case) -> list[str]:
        c = by_id.get(case.id, case)
        text = c.query_text() if compact else c.context_text(repo)
        return llm_pick_from_shortlist(llm, text, shortlister(c)[:n_short], decisive=decisive)
    return classify


def agreement_gated_fusion(a: CaseClassifier, b: CaseClassifier, extra: CaseClassifier,
                           extra_weight: float) -> CaseClassifier:
    """RRF of `a` and `b`; `extra` joins (at `extra_weight`) only when `a` and `b` disagree at rank 1.
    When the two main voters agree, a weak third signal can't reshuffle ranks 2-3 either."""
    pair = fused_classifier(a, b)
    triple = fused_classifier(a, b, extra, weights=(1.0, 1.0, extra_weight))

    def classify(case: Case) -> list[str]:
        ra, rb = a(case) or [], b(case) or []
        agree = bool(ra) and bool(rb) and ra[0] == rb[0]
        return pair(case) if agree else triple(case)
    return classify


def guarded_voter(voter: CaseClassifier, judges: tuple[CaseClassifier, ...], need: int,
                  label: str = "timing") -> CaseClassifier:
    """`voter`'s ranking, or [] (abstain) when it puts `label` first while at least `need` of `judges` put a
    different label first. An empty judge ranking never counts as disagreement."""
    if need < 1:
        raise ValueError(f"guarded_voter: need must be >= 1, got {need}")

    def classify(case: Case) -> list[str]:
        ranked = list(voter(case) or [])
        if ranked and ranked[0] == label:
            against = sum(1 for j in judges if (j(case) or [label])[0] != label)
            if against >= need:
                return []
        return ranked
    return classify


def corroborated_first(fused: CaseClassifier, judges: tuple[CaseClassifier, ...], need: int,
                       label: str = "timing") -> CaseClassifier:
    """`fused`'s ranking, except that `label` keeps rank 1 only if at least `need` of `judges` also put it
    first; otherwise ranks 1 and 2 swap. The top-3 set never changes, so top-3 accuracy can't move.
    Meant for `timing`, the symptom most flaky failures show (a timeout), whichever cause is behind it."""
    if need < 1:
        raise ValueError(f"corroborated_first: need must be >= 1, got {need}")

    def classify(case: Case) -> list[str]:
        ranked = list(fused(case) or [])
        if len(ranked) >= 2 and ranked[0] == label:
            support = sum(1 for j in judges if (j(case) or [None])[0] == label)
            if support < need:
                ranked[0], ranked[1] = ranked[1], ranked[0]
        return ranked
    return classify


def stored_rankings(triage: dict) -> dict[str, dict[str, list[str]]]:
    """{row name: {case id: full ranking}} from a saved triage.json. Rows saved before v13 have no `ranked`
    field; this raises so a replay can't silently fall back to guessed ranks 4-7."""
    out: dict[str, dict[str, list[str]]] = {}
    for r in triage.get("rows", []):
        if "ranked" not in r:
            raise ValueError(f"row {r.get('classifier')!r} / {r.get('case')!r} has no full 'ranked' list "
                             f"(saved before v13); an exact replay is not possible")
        out.setdefault(r["classifier"], {})[r["case"]] = list(r["ranked"])
    return out


def replay_classifier(rankings: dict[str, list[str]]) -> CaseClassifier:
    """A classifier that returns a saved row's full ranking per case id (for exact offline replays)."""
    return lambda case: list(rankings.get(case.id, []))


def memo_by_id(fn: CaseClassifier) -> CaseClassifier:
    """Cache a classifier's answer per `case.id`, so a fusion row can reuse an LLM row's answers without
    paying for (or re-sampling) a second LLM call."""
    seen: dict[str, list[str]] = {}

    def classify(case: Case) -> list[str]:
        if case.id not in seen:
            seen[case.id] = list(fn(case))
        return list(seen[case.id])
    return classify

def llm_classifier(llm) -> Classifier:
    from .agent import llm_classify
    return lambda text: [llm_classify(llm, text)]


def eval_triage(cases: list[Case], classifiers: dict[str, tuple[CaseClassifier, object]]) -> dict:
    """classifiers: name -> (fn(case) -> ranked causes, cost_object_with_calls/tokens or None).
    Wrap text-only classifiers with `on_text`."""
    labelled = _labelled(cases)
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
            # `ranked` keeps the whole ranking so fusions can be replayed exactly from a saved run
            # (with only the top 3, ranks 4-7 had to be guessed and a replayed top-3 could differ live).
            rows.append({"classifier": name, "case": c.id, "label": c.cause, "predicted": ranked[:3],
                         "ranked": list(ranked), "top1": hit1, "top3": hit3})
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

def portable_path(path) -> str | None:
    """Last component of a local path, for files that get committed: `C:\\Users\\me\\Temp\\distributed` and
    `/home/me/distributed/` both give `distributed`. Keeps user names and machine layouts out of results.
    None/'' stays None."""
    if not path:
        return None
    parts = [p for p in str(path).replace("\\", "/").split("/") if p]
    return parts[-1] if parts else str(path)


def _section_lines(name: str, res: dict) -> list[str]:
    """SUMMARY.md lines for one result section. Raises KeyError/TypeError on a malformed section."""
    lines: list[str] = []
    s = res["summary"]
    if name == "triage":
        lines += ["## 10b. Cause classification (top-k accuracy vs hand labels)", "",
                  "| classifier | n | top-1 | top-3 | ms / case | LLM tokens |", "|---|---|---|---|---|---|"]
        for cname, v in s.items():
            if cname == "majority_class":
                continue
            lines.append(f"| {cname} | {v['n']} | {v['top1']:.0%} | {v['top3']:.0%} | {v['ms_per_case']} | {v['llm_tokens']} |")
        m = s.get("majority_class")
        if m:
            lines.append(f"| always `{m['label']}` (majority) | {m['n']} | {m['top1']:.0%} | — | 0 | 0 |")
        meta = res.get("meta")
        if isinstance(meta, dict):  # older triage.json files have no meta
            lines += ["", f"Run: SIE `{meta.get('sie')}` ({meta.get('embed_model')}), repo "
                          f"`{portable_path(meta.get('repo'))}` {'found' if meta.get('repo_found') else 'MISSING'}, "
                          f"test source {meta.get('test_source_resolved')}, LLM rows "
                          f"{'on' if meta.get('llm') else 'off'}, shortlist from {meta.get('shortlist_source')}."]
            if meta.get("skipped_rows"):
                lines.append(f"Skipped ({meta.get('skip_reason') or 'no test source'}): "
                             + ", ".join(meta["skipped_rows"]) + ". Not comparable with runs that include them.")
    elif name == "retrieval":
        lines += ["## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)", "",
                  "| retrieval | n | Hit@3 (same test file / touched file) | leaks |", "|---|---|---|---|"]
        lines += [f"| {m} | {v['n']} | {v['hit@3']:.0%} | {v['leaks']} |" for m, v in s.items()]
    elif name == "e2e":
        cols = list(s)
        lines += ["## 10d. End-to-end, with vs without SIE", "", "| metric | " + " | ".join(cols) + " |",
                  "|---|" + "---|" * len(cols)]
        for metric in ("cases", "verified_fixes", "llm_tokens_per_case", "repro_attempts_per_case",
                       "fix_attempts_per_case", "seconds_per_case", "false_repro_caught"):
            lines.append(f"| {metric} | " + " | ".join(str(s[c][metric]) for c in cols) + " |")
        lines.append("")
        lines += ["| case | SIE | status | repro | fix w/ repro | fix w/o repro | tokens |", "|---|---|---|---|---|---|---|"]
        for r in res["rows"]:
            fmt = lambda d: f"{d['failed'] + d['errors']}/{d['count']}" if d else "—"
            lines.append(f"| {r['case']} | {'yes' if r['use_sie'] else 'no'} | {r['status']} | {fmt(r['repro'])} | "
                         f"{fmt(r['fix_with_repro'])} | {fmt(r['fix_without_repro'])} | {r['llm_tokens']} |")
    lines.append("")
    return lines


SECTIONS = ("triage", "retrieval", "e2e")
MODES = SECTIONS + ("all",)


def write_summary(results: dict, out_dir: str | Path, write_json=None) -> Path:
    """Write `<name>.json` for each section in `write_json` (default: all of `results`) and SUMMARY.md
    for every section in `results`."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, res in results.items():
        if write_json is None or name in write_json:
            (out / f"{name}.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    lines = ["# Heisenhound benchmark summary", ""]
    for name in SECTIONS:
        if name in results:
            lines += _section_lines(name, results[name])
    p = out / "SUMMARY.md"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _load_sibling(path: Path, name: str, say) -> dict | None:
    """A previously written `<name>.json`, or None (with a warning) if it is unreadable or malformed."""
    try:
        res = json.loads(path.read_text(encoding="utf-8"))
        _section_lines(name, res)  # must render
        return res
    except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError) as e:
        say(f"warning: ignoring {path} ({type(e).__name__}: {e}); it is left as is and not in SUMMARY.md")
        return None


def _parse_only(only: str | None, cases: list[Case]) -> list[Case]:
    if only is None or not only.strip():
        return cases
    ids = [s.strip() for s in only.split(",") if s.strip()]
    if not ids:
        raise ValueError(f"--only {only!r} names no case ids")
    known = {c.id for c in cases}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ValueError(f"--only: unknown case id(s) {', '.join(unknown)}")
    wanted = set(ids)
    return [c for c in cases if c.id in wanted]


def source_coverage(cases: list[Case], repo: str | Path | None) -> tuple[int, int]:
    """(labelled cases whose pre-fix test source resolves, labelled cases)."""
    labelled = _labelled(cases)
    return sum(bool(c.test_source(repo)) for c in labelled), len(labelled)


def main(cases_path, mode="triage", out=None, offline=False, index_dir=".heisenhound/index",
         repo=None, only=None, runs=30, llm_baseline=False, console=None, overwrite=False):
    """Run the benchmark. `out` defaults to bench/results; existing result files there (or in `out`)
    are only replaced with `overwrite=True`, so a casual run can't clobber committed numbers."""
    from .sie_layer import FakeSIE, make_sie
    say = console.print if console else print
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {', '.join(MODES)}")
    run = SECTIONS if mode == "all" else (mode,)
    out_dir = Path(out or DEFAULT_OUT)
    targets = [out_dir / f"{name}.json" for name in run] + [out_dir / "SUMMARY.md"]
    clobbered = [p.name for p in targets if p.exists()]
    if clobbered and not overwrite:
        raise FileExistsError(f"{out_dir} already has {', '.join(clobbered)}; pass --overwrite to replace "
                              f"them or --out <new dir>")
    settings = Settings.from_env()
    cases = _parse_only(only, load_cases(cases_path))
    repo = repo or settings.target_repo
    sie = make_sie(settings, offline=offline)
    results = {}
    if "triage" in run:
        # Keywords read clue_text() (query_text + nodeid + traceback clues); SIE rows keep query_text().
        keywords = on_text(keyword_classifier(FakeSIE()), text_of=Case.clue_text)
        sname = type(sie).__name__
        knn_log = knn_classifier(sie, cases)
        classifiers = {f"SIE ({sname})": (on_text(sie_classifier(sie)), None),
                       f"SIE kNN ({sname})": (knn_log, None),
                       f"SIE kNN, hub-corrected m={HUB_M} ({sname})": (
                           knn_classifier(sie, cases, hub_correction=HUB_M), None),
                       "label prior (leave-one-out, no SIE)": (prior_classifier(cases), None),
                       "keyword baseline": (keywords, None)}
        repo_ok = bool(repo and Path(repo).is_dir())
        found, total = source_coverage(cases, repo) if repo_ok else (0, len(_labelled(cases)))
        skipped: list[str] = []
        skip_reason = ""
        knn_ctx = None
        if found == 0:
            # Without sources these rows would silently be log-only; leave them out instead.
            skip_reason = f"TARGET_REPO {portable_path(repo)!r} does not exist" if not repo_ok else \
                f"no test source resolved in {portable_path(repo)!r} for any of {total} cases"
            skipped += ["SIE kNN log+test source", "SIE kNN log+test source, hub-corrected",
                        "SIE kNN log+source + keywords (fusion)"]
            say(f"warning: {skip_reason}; skipping the log+test source rows (kNN, fusion, LLM)")
        else:
            if found < total:
                say(f"warning: test source resolved for only {found}/{total} cases in {repo!r}; "
                    f"the others use log text only in the log+test source rows")
            ctx = (lambda c: c.context_text(repo))
            knn_ctx = knn_classifier(sie, cases, text_of=ctx)
            classifiers[f"SIE kNN log+test source ({sname})"] = (knn_ctx, None)
            knn_ctx_hub = knn_classifier(sie, cases, text_of=ctx, hub_correction=HUB_M)
            classifiers[f"SIE kNN log+test source, hub-corrected m={HUB_M} ({sname})"] = (knn_ctx_hub, None)
            classifiers["SIE kNN log+source + keywords (fusion)"] = (
                fused_classifier(knn_ctx, keywords, weights=(1.0, KEYWORD_W)), None)
        llm_ran = False
        if llm_baseline and not settings.has_llm:
            say("warning: --llm-baseline given but no LLM is configured; skipping the LLM rows "
                "(set LLM_PROVIDER=sie to use SIE_API_KEY, or CLAUDE_API_KEY, or LLM_BASE_URL + LLM_API_KEY)")
        if llm_baseline and settings.has_llm:
            from .llm import make_llm
            from .agent import llm_rank_causes
            llm = make_llm(settings)
            llm_ran = True
            name = getattr(llm, "model", settings.llm_model)
            classifiers[f"LLM raw-log ({name})"] = (on_text(llm_classifier(llm)), llm)
            # These two read key lines only, so they need no repo. Their shortlist comes from the
            # log+source kNN when sources resolve, else from the log-only kNN.
            classifiers[f"LLM ranked, key lines only, no SIE ({name})"] = (  # control for the compact SIE row
                (lambda c: llm_rank_causes(llm, c.query_text())), llm)
            classifiers[f"SIE kNN shortlist -> LLM, key lines only ({name})"] = (
                sie_then_llm_classifier(llm, knn_ctx or knn_log, cases, repo, compact=True), llm)
            if knn_ctx is not None:
                # memo_by_id only caches; these two rows behave exactly as before.
                ranked = memo_by_id(llm_context_classifier(llm, cases, repo))
                shortlisted = memo_by_id(sie_then_llm_classifier(llm, knn_ctx, cases, repo, compact=False))
                classifiers[f"LLM log+test source, ranked ({name})"] = (ranked, llm)
                classifiers[f"SIE kNN shortlist -> LLM, log + test source ({name})"] = (shortlisted, llm)
                # New: hub-corrected shortlist + root-cause prompt, and its RRF fusion with the hub kNN.
                # The fusion row reuses that row's answers (memo_by_id): 0 extra LLM tokens, no re-sampling.
                decisive = memo_by_id(sie_then_llm_classifier(llm, knn_ctx_hub, cases, repo, compact=False,
                                                              decisive=True))
                classifiers[f"SIE hub kNN m={HUB_M} shortlist -> LLM, decisive, log + test source ({name})"] = (
                    decisive, llm)
                classifiers[f"SIE hub kNN m={HUB_M} + decisive LLM (RRF 1:1, reuses its answers) ({name})"] = (
                    fused_classifier(knn_ctx_hub, decisive), None)
                # v5: a fusion only helps if the LLM vote is independent of the kNN vote. With the hub
                # shortlist in the prompt, v4's decisive Qwen copied kNN's top-1 on 12/26 cases. So add a
                # decisive read that never sees the shortlist, and fuse hub kNN with each independent read.
                independent = memo_by_id(llm_context_classifier(llm, cases, repo, decisive=True))
                classifiers[f"LLM log+test source, ranked, decisive, no shortlist ({name})"] = (independent, llm)
                for label, other in (("independent decisive LLM", independent), ("LLM ranked", ranked),
                                     ("kNN-shortlist LLM", shortlisted)):
                    classifiers[f"SIE hub kNN m={HUB_M} + {label} (RRF 1:1, reuses its answers) ({name})"] = (
                        fused_classifier(knn_ctx_hub, other), None)
                # v6: two LLM reads plus the hub kNN at weight 2, so SIE and LLM evidence weigh the same.
                # Chosen on stored v4+v5 answers (14/26 top-1 in both, vs 13 and 14 for hub + shortlist).
                classifiers[f"SIE hub kNN m={HUB_M} x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) ({name})"] = (
                    fused_classifier(knn_ctx_hub, shortlisted, ranked, weights=(2.0, 1.0, 1.0)), None)
                # v7: a third, text-only voter (keywords on clue_text, [] when nothing matches) at the same
                # KEYWORD_W as the kNN+keywords row, so it mostly breaks hub-vs-LLM ties. 0 extra LLM calls.
                classifiers[f"SIE hub kNN m={HUB_M} + kNN-shortlist LLM + keywords (RRF 1:1:{KEYWORD_W}) ({name})"] = (
                    fused_classifier(knn_ctx_hub, shortlisted, keywords, weights=(1.0, 1.0, KEYWORD_W)), None)
                # v11: the 2:1:1 row (hub kNN weighed like the two Qwen reads together) plus the keyword voter
                # at KEYWORD_W. Replayed on stored v9 and v10 answers: 16/28 top-1 in both. 0 extra LLM calls.
                classifiers[f"SIE hub kNN m={HUB_M} x2 + kNN-shortlist LLM + LLM ranked + keywords "
                            f"(RRF 2:1:1:{KEYWORD_W}) ({name})"] = (
                    fused_classifier(knn_ctx_hub, shortlisted, ranked, keywords,
                                     weights=(2.0, 1.0, 1.0, KEYWORD_W)), None)
                # v12: same as the v11 row, but the keyword voter abstains when it says `timing` first and at
                # least 2 of the 3 reads that don't see the plain kNN shortlist (ranked, root-cause, independent
                # root-cause) put another label first. All three are memo_by_id rows: 0 extra LLM calls.
                classifiers[f"SIE hub kNN m={HUB_M} x2 + kNN-shortlist LLM + LLM ranked + keywords, timing vote "
                            f"vetoed by 2 of 3 LLM reads (RRF 2:1:1:{KEYWORD_W}) ({name})"] = (
                    fused_classifier(knn_ctx_hub, shortlisted, ranked,
                                     guarded_voter(keywords, (ranked, decisive, independent), need=2),
                                     weights=(2.0, 1.0, 1.0, KEYWORD_W)), None)
                # v13: `timing` keeps rank 1 only if at least 2 of the 3 reads that don't see the plain kNN
                # shortlist (ranked, root-cause, independent root-cause) also put it first; otherwise ranks 1-2
                # swap. Top-3 sets are unchanged. Rule from pooled v11+v12: with <2 of 3 timing votes, 0 of 11
                # fused timing-first picks were timing. Uses memo_by_id answers only: 0 extra LLM calls.
                corroborators = (ranked, decisive, independent)
                classifiers[f"SIE hub kNN m={HUB_M} x2 + kNN-shortlist LLM + LLM ranked (RRF 2:1:1), timing first "
                            f"only if 2 of 3 LLM reads agree ({name})"] = (
                    corroborated_first(fused_classifier(knn_ctx_hub, shortlisted, ranked, weights=(2.0, 1.0, 1.0)),
                                       corroborators, need=2), None)
                classifiers[f"SIE hub kNN m={HUB_M} x2 + kNN-shortlist LLM + LLM ranked + keywords "
                            f"(RRF 2:1:1:{KEYWORD_W}), timing first only if 2 of 3 LLM reads agree ({name})"] = (
                    corroborated_first(fused_classifier(knn_ctx_hub, shortlisted, ranked, keywords,
                                                        weights=(2.0, 1.0, 1.0, KEYWORD_W)),
                                       corroborators, need=2), None)
                # v8: same three voters, but keywords only vote when hub kNN and the LLM disagree at rank 1.
                classifiers[f"SIE hub kNN m={HUB_M} + kNN-shortlist LLM + keywords only on disagreement ({name})"] = (
                    agreement_gated_fusion(knn_ctx_hub, shortlisted, keywords, KEYWORD_W), None)
            else:
                skipped += ["LLM log+test source, ranked", "SIE kNN shortlist -> LLM, log + test source",
                            "SIE hub kNN shortlist -> LLM, decisive", "SIE hub kNN + decisive LLM (RRF)",
                            "LLM log+test source, ranked, decisive, no shortlist", "SIE hub kNN + LLM fusions"]
        results["triage"] = eval_triage(cases, classifiers)
        results["triage"]["meta"] = {
            "sie": sname, "embed_model": getattr(sie, "embed_model", None),
            "knn": {"k": 5, "hub_correction_row_m": HUB_M, "text": "query_text"},
            "repo": portable_path(repo), "repo_found": repo_ok,
            "test_source_resolved": f"{found}/{total}",
            "shortlist_source": "log+test source kNN" if knn_ctx is not None else "log-only kNN",
            "decisive_shortlist_source": f"log+test source kNN, hub-corrected m={HUB_M}" if knn_ctx is not None else None,
            "llm": llm_ran, "skipped_rows": skipped, "skip_reason": skip_reason}
        say(results["triage"]["summary"])
    if "retrieval" in run:
        from .history import FixIndex
        index = FixIndex.load(index_dir)
        results["retrieval"] = eval_retrieval(cases, index, sie, repo)
        say(results["retrieval"]["summary"])
    if "e2e" in run:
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
    computed = set(results)
    # keep previously computed sections in SUMMARY.md (their files are not rewritten)
    for name in SECTIONS:
        f = out_dir / f"{name}.json"
        if name not in results and f.exists():
            prev = _load_sibling(f, name, say)
            if prev is not None:
                results[name] = prev
    path = write_summary(results, out_dir, write_json=computed)
    say(f"wrote {path}")
    return results