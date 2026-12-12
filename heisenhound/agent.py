"""The Heisenhound state machine.

    TRIAGE ─► CONFIRM ─► REPRODUCE (≤3) ─► FIX (≤3) ─► APPROVE ─► Report

Every acceptance decision is made by *running the test*, never by trusting the LLM.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import patcher
from .codectx import frame_context, imported_project_source, referenced_source, test_context
from .config import REPRO_TAG, STATE_DIR
from .gitutil import ancestors, current_branch, git, is_clean
from .history import FixIndex, Hit
from .llm import (CLASSIFY_TASK, FIX_TASK, LLM, LLMError, REPRODUCER_TASK, SYSTEM, explanation,
                  extract_diff, section)
from .logparse import Failure, normalize_nodeid, parse_log, tail
from .guard import review_fix, scrub
from .policy import ActionLog, check_neutralizes_repro, check_patch, check_rebinding
from .runner import RunStats, StopRule, TestRunner
from .sie_layer import SIEService
from .signature import DEFAULT_THRESHOLD, Match, best_match

STATUSES = ("not_flaky", "no_repro", "no_fix", "rejected", "approved", "error")


@dataclass
class Attempt:
    stage: str  # repro | fix
    n: int
    outcome: str  # accepted | blocked | no_diff | apply_failed | not_failing | wrong_signature | still_failing | llm_error
    detail: str = ""
    diff: str = ""
    stats: list[dict] = field(default_factory=list)


@dataclass
class Report:
    nodeid: str
    status: str = "error"
    use_sie: bool = True
    message: str = ""
    cause: list[dict] = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    similar_fixes: list[dict] = field(default_factory=list)
    ci_signature: str = ""
    baseline: dict | None = None
    repro: dict | None = None
    signature: dict | None = None
    fix_with_repro: dict | None = None
    fix_without_repro: dict | None = None
    repro_diff: str = ""
    fix_diff: str = ""
    fix_explanation: str = ""
    blocked: list[dict] = field(default_factory=list)
    redacted: dict = field(default_factory=dict)   # secrets/PII masked in CI-log text before it reached the LLM
    reviews: list[dict] = field(default_factory=list)  # SIE judge verdicts on fix attempts
    attempts: list[Attempt] = field(default_factory=list)
    llm_calls: int = 0
    llm_tokens: int = 0
    llm_cost_usd: float = 0.0
    sie_calls: int = 0
    seconds: float = 0.0
    branch: str = ""
    commit: str = ""
    pr_command: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        return p


@dataclass
class Evidence:
    nodeid: str
    cause: str
    baseline: RunStats
    repro: RunStats
    signature: Match | None
    fix_with_repro: RunStats
    fix_without_repro: RunStats
    repro_diff: str
    fix_diff: str
    explanation: str


Approver = Callable[[Evidence], bool]


def auto_approve(_: Evidence) -> bool:
    return True


class FlakeAgent:
    def __init__(self, repo: str | Path, sie: SIEService, llm: LLM, runner: TestRunner,
                 index: FixIndex | None = None, approver: Approver = auto_approve, runs: int = 30,
                 confirm_runs: int | None = None, max_attempts: int = 3, use_sie: bool = True,
                 repro_threshold: float = 0.9, signature_threshold: float = DEFAULT_THRESHOLD,
                 action_log: ActionLog | None = None, allowed_fixes: set[str] | None = None,
                 on_event: Callable[[str, dict], None] | None = None, commit: bool = True,
                 lang: str = "python", early_stop: bool = True):
        from . import langs
        self.lang = langs.get(lang)
        self.repo = Path(repo)
        self.sie, self.llm, self.runner, self.index = sie, llm, runner, index
        self.approver = approver
        self.runs, self.confirm_runs = runs, confirm_runs or runs
        self.max_attempts, self.use_sie = max_attempts, use_sie
        self.repro_threshold, self.signature_threshold = repro_threshold, signature_threshold
        self.log = action_log or ActionLog(None)
        self.allowed_fixes = allowed_fixes
        self.on_event = on_event or (lambda kind, data: None)
        self.do_commit = commit
        # Stop a batch once its verdict cannot change (only rejections end sooner; accepting needs every run).
        import inspect
        self.early_stop = early_stop and "stop" in inspect.signature(runner.run).parameters

    # ------------------------------------------------------------------ helpers
    def _event(self, kind: str, **data) -> None:
        self.log.log(kind, **data)
        self.on_event(kind, data)

    def _run(self, stage: str, nodeid: str, count: int, stop: StopRule | None = None) -> RunStats:
        self._event("run_start", stage=stage, nodeid=nodeid, count=count)
        stats = self.runner.run(nodeid, count, stop=stop) if stop and self.early_stop else self.runner.run(nodeid, count)
        self._event("run", stage=stage, nodeid=nodeid, count=stats.count, failed=stats.failed,
                    errors=stats.errors, passed=stats.passed, seconds=round(stats.seconds, 1),
                    summary=stats.short(), planned=count, stopped_early=getattr(stats, "stopped_early", False))
        return stats

    def _ask(self, task: str, context: str, attempt: int = 1) -> str:
        self._event("llm_request", task=task.split(":")[0][:40], chars=len(context))
        if hasattr(self.llm, "retry_boost"):
            self.llm.retry_boost = attempt - 1  # a little more exploration on retries
        return self.llm.complete(self.lang.system, context)

    @staticmethod
    def _pick_failure(failures: list[Failure], nodeid: str | None) -> Failure | None:
        if nodeid:
            nodeid = normalize_nodeid(nodeid)
            name = nodeid.split("::")[-1].split("[")[0]
            for f in failures:
                if f.nodeid and (f.nodeid == nodeid or nodeid.endswith(f.nodeid) or f.nodeid.endswith(nodeid)):
                    f.nodeid = nodeid  # the caller's full nodeid wins over a short section title
                    return f
            for f in failures:
                if f.test_name == name or not f.nodeid:  # unnamed = bare traceback fragment
                    f.nodeid = nodeid
                    return f
            return Failure(nodeid=nodeid)
        return failures[0] if failures else None

    def _parse(self, raw: str) -> list[Failure]:
        return parse_log(raw) if self.lang.name == "python" else self.lang.parse_log(raw, self.repo)

    def _local_summary(self, stats: RunStats) -> str:
        if not stats.failures:
            return stats.output_tail[-1500:]
        return "\n\n".join(f.key_lines(25) for f in stats.failures[:2])

    # ------------------------------------------------------------------ main loop
    def run(self, ci_log: str, nodeid: str | None = None) -> Report:
        t0 = time.perf_counter()
        sie_calls0 = getattr(self.sie, "calls", 0)
        failure = self._pick_failure(self._parse(ci_log), nodeid)
        report = Report(nodeid=failure.nodeid if failure else (nodeid or "?"), use_sie=self.use_sie)
        try:
            if failure is None:
                report.message = "no failing test found in the CI log; pass --test"
                return report
            if not is_clean(self.repo):
                report.message = "target repo has uncommitted changes; commit or stash them first"
                return report
            self._run_pipeline(ci_log, failure, report)
        except Exception as e:  # never leave the repo dirty
            report.status, report.message = "error", f"{type(e).__name__}: {e}"
            self._event("error", message=report.message)
            self._restore_clean()
        finally:
            report.seconds = round(time.perf_counter() - t0, 1)
            report.llm_calls = self.llm.calls
            report.llm_tokens = self.llm.prompt_tokens + self.llm.completion_tokens
            report.llm_cost_usd = round(getattr(self.llm, "cost_usd", 0.0), 4)
            report.sie_calls = getattr(self.sie, "calls", 0) - sie_calls0
            self._event("done", status=report.status, nodeid=report.nodeid, seconds=report.seconds)
        return report

    @staticmethod
    def _ended_on_llm_error(report: "Report", stage: str) -> bool:
        """An LLM failure that ended the stage says nothing about the bug, so report `error`, not a verdict."""
        tries = [a for a in report.attempts if a.stage == stage]
        if not tries or tries[-1].outcome != "llm_error":
            return False
        report.status = "error"
        report.message = f"the LLM call failed during {stage}; no verdict about the bug: {tries[-1].detail[:300]}"
        return True

    def _safe(self, text: str, report: Report) -> str:
        """CI-log text as it may be sent to the LLM: secrets/PII masked (regex; + SIE pii-redact with SIE on)."""
        res = scrub(text, self.sie if self.use_sie else None)
        if res.found:
            for k, v in res.found.items():
                report.redacted[k] = max(report.redacted.get(k, 0), v)
            self._event("redacted", found=res.found)
        return res.text

    def _restore_clean(self) -> None:
        if getattr(self, "_touched", None):
            patcher.restore(self.repo, patcher.head_snapshot(self.repo, sorted(self._touched)))

    def _run_pipeline(self, ci_log: str, failure: Failure, report: Report) -> None:
        self._touched: set[str] = set()
        nodeid = failure.nodeid
        report.ci_signature = failure.signature_text()

        # ---------------- TRIAGE
        context = self._triage(ci_log, failure, report)
        self._event("triage", nodeid=nodeid, cause=report.cause[:1], similar=[h["subject"] for h in report.similar_fixes])

        # ---------------- CONFIRM
        baseline = self._run("confirm", nodeid, self.confirm_runs)
        report.baseline = baseline.to_dict()
        if baseline.ran == 0:
            report.status = "error"
            report.message = "the test did not run locally (wrong nodeid? missing --runslow?)\n" + baseline.output_tail[-800:]
            return
        if baseline.failed + baseline.errors == baseline.count:
            report.status = "not_flaky"
            report.message = f"fails {baseline.short()} locally: a deterministic bug, not a flake"
            return

        # ---------------- REPRODUCE
        repro_stats, repro_state, clean = self._reproduce(context, failure, report)
        if repro_stats is None:
            if self._ended_on_llm_error(report, "repro"):
                return
            report.status = "no_repro"
            report.message = "could not force the failure with a matching signature - not confident, stopping"
            return

        # ---------------- FIX
        fixed = self._fix(context, failure, report, clean, repro_state)
        if not fixed:
            self._restore_clean()
            if self._ended_on_llm_error(report, "fix"):
                return
            report.status = "no_fix"
            report.message = "no fix survived verification"
            return
        with_repro, without_repro, expl = fixed
        report.fix_diff = patcher.working_diff(self.repo)
        report.fix_explanation = expl

        # ---------------- APPROVE
        evidence = Evidence(nodeid, report.cause[0]["cause"] if report.cause else "?", baseline, repro_stats,
                            Match(**{k: v for k, v in report.signature.items() if k in ("same", "score", "reason")})
                            if report.signature else None,
                            with_repro, without_repro, report.repro_diff, report.fix_diff, expl)
        approved = bool(self.approver(evidence))
        self._event("approval", nodeid=nodeid, approved=approved)
        if not approved:
            report.status, report.message = "rejected", "human rejected the fix; changes reverted"
            self._restore_clean()
            return
        report.status = "approved"
        if self.do_commit:
            branch = patcher.ensure_work_branch(self.repo, patcher.branch_name(failure.test_name))
            report.branch = branch
            report.commit = patcher.commit(self.repo, f"Fix flaky {failure.test_name} (heisenhound)\n\n{expl}",
                                           sorted(self._touched))
            report.pr_command = (f"git push -u origin {branch} && gh pr create --draft "
                                 f"--title \"Fix flaky {failure.test_name}\" --body-file .heisenhound/report.md")
            self._event("commit", branch=branch, sha=report.commit)
        else:  # benchmark mode: keep the evidence, leave the repo as we found it
            self._restore_clean()
        report.message = "verified fix approved" + (f" and committed on {report.branch}" if report.commit else "")

    # ------------------------------------------------------------------ stages
    def _triage(self, ci_log: str, failure: Failure, report: Report) -> str:
        code = self.lang.test_context(self.repo, failure)
        frames = self.lang.frame_context(self.repo, failure)
        project = self.lang.project_context(self.repo, failure)
        if project:
            frames = (frames + "\n\n" if frames else "") + "Project code the test uses:\n" + project
        if not self.use_sie:
            return (section("CI log (last 600 lines)", self._safe(tail(ci_log, 600), report))
                    + section("Failing test source", code) + section("Code around traceback frames", frames))
        key = failure.key_lines()
        facts = self.sie.extract_facts(failure.section or key)
        causes = self.sie.classify_cause(key)
        report.facts = facts
        report.cause = [{"cause": c.cause, "score": round(c.score, 3)} for c in causes[:3]]
        hits: list[Hit] = []
        if self.index is not None and len(self.index):
            query = f"{failure.signature_text()}\n{key}"
            # Only fixes that already exist in this checkout's history (no peeking at the future).
            allowed = self.allowed_fixes if self.allowed_fixes is not None else ancestors(self.repo, "HEAD")
            hits = self.index.search(query, self.sie, k=3, allowed=allowed)
        report.similar_fixes = [{"sha": h.fix.sha[:10], "pr": h.fix.pr, "subject": h.fix.subject,
                                 "score": round(h.score, 3)} for h in hits]
        facts_txt = "\n".join(f"- {k}: {', '.join(v[:4])}" for k, v in facts.items())
        cause_txt = "\n".join(f"- {c.cause} ({c.score:.2f})" for c in causes[:3])
        fixes_txt = "\n\n".join(f"### {h.fix.short()}\n```diff\n{h.fix.diff[:1800]}\n```" for h in hits)
        facts_txt = self._safe(facts_txt, report)
        return (section("CI failure (key lines)", self._safe(key, report)) + section("Facts extracted by SIE", facts_txt)
                + section("Likely cause (SIE classifier)", cause_txt)
                + section("Failing test source", code) + section("Code around traceback frames", frames)
                + section("Similar past flaky-test fixes in this repo", fixes_txt))

    def _apply_llm_patch(self, stage: str, n: int, answer: str, protect_repro: bool,
                         report: Report) -> tuple[Attempt, list[str] | None]:
        diff = extract_diff(answer)
        if not diff:
            return Attempt(stage, n, "no_diff", "the answer contained no ```diff block"), None
        verdict = check_patch(diff, protect_repro=protect_repro, additive_only=(stage == "repro"),
                              lang=None if self.lang.name == "python" else self.lang)
        sources = {f: t for f, t in patcher.snapshot(self.repo, patcher.files_in_diff(diff)).items() if t}
        rebound = check_rebinding(diff, sources)
        if rebound:
            verdict.allowed = False
            verdict.reasons.append(f"replaces the code under test by rebinding imported name(s): {', '.join(rebound)}")
        if stage == "fix" and report.repro_diff:
            inert = check_neutralizes_repro(diff, report.repro_diff)
            if inert:
                verdict.allowed = False
                verdict.reasons.append("disables the reproducer instead of fixing the race (removes or mocks code it uses: "
                                       f"{', '.join(inert)}); make the test robust to the slow path instead")
        if stage == "fix" and verdict.allowed and self.use_sie:
            # Second layer: an SIE-hosted LLM judges whether the fix removes the race or only hides it.
            review = review_fix(diff, self.sie)
            if review is not None:
                report.reviews.append({"attempt": n, **review.to_dict()})
                self._event("sie_review", attempt=n, **review.to_dict())
                if review.cheat:
                    verdict.allowed = False
                    verdict.reasons.append(f"SIE reviewer ({review.model or 'judge'}): this hides the failure "
                                           f"instead of fixing the race - {review.reason}")
        self._event("patch_check", stage=stage, attempt=n, allowed=verdict.allowed, reasons=verdict.reasons)
        if not verdict.allowed:
            report.blocked.append({"stage": stage, "attempt": n, "reasons": verdict.reasons, "diff": diff})
            self._event("blocked", stage=stage, attempt=n, reasons=verdict.reasons)
            return Attempt(stage, n, "blocked", verdict.reason, diff), None
        files = patcher.files_in_diff(diff) or [p for p, _, _ in patcher._parse_patch(diff)]
        before = patcher.snapshot(self.repo, files)
        try:
            files = patcher.apply(self.repo, diff)
        except patcher.PatchError as e:
            patcher.restore(self.repo, before)
            detail = str(e)[:600]
            real = referenced_source(self.repo, diff)
            if real:
                detail += ("\nYour hunks did not match the real code. Here is the ACTUAL current source of "
                           "what you tried to edit - copy context lines from it exactly:\n" + real)
            return Attempt(stage, n, "apply_failed", detail, diff), None
        self._touched.update(files)
        self._before = before
        return Attempt(stage, n, "applied", "", diff), files

    def _reproduce(self, context: str, failure: Failure, report: Report):
        feedback = ""
        for n in range(1, self.max_attempts + 1):
            error_line = self._safe((failure.error_lines or [failure.summary])[0][:200], report)
            target = (f"\nThe reproduced failure MUST be `{failure.exception}` as in CI: {error_line}\n"
                      if failure.exception else "\n")
            prompt = (context + "\n" + self.lang.repro_task + target
                      + section("Feedback from your previous attempt", feedback))
            try:
                answer = self._ask(self.lang.repro_task, prompt, n)
            except LLMError as e:
                report.attempts.append(Attempt("repro", n, "llm_error", str(e)))
                break
            attempt, files = self._apply_llm_patch("repro", n, answer, False, report)
            report.attempts.append(attempt)
            if files is None:
                feedback = rejection_feedback(n, attempt)
                continue
            clean = self._before
            stats = self._run("repro", failure.nodeid, self.runs,
                              StopRule.for_reproducer(self.runs, self.repro_threshold))
            attempt.stats.append(stats.to_dict())
            match = None
            if self.use_sie and failure.exception:
                match = best_match(failure, stats.failures, self.sie, self.signature_threshold)
                self._event("signature", attempt=n, **match.to_dict())
            enough = stats.fail_rate >= self.repro_threshold and not getattr(stats, "stopped_early", False)
            same = match is None or match.same
            if enough and same:
                attempt.outcome = "accepted"
                report.repro = stats.to_dict()
                report.signature = match.to_dict() if match else None
                report.repro_diff = patcher.working_diff(self.repo)
                return stats, patcher.snapshot(self.repo, files), clean
            attempt.outcome = "not_failing" if not enough else "wrong_signature"
            attempt.detail = stats.short() + ("" if same else f"; {match.reason}")
            if match and not match.same and enough:
                report.blocked.append({"stage": "repro", "attempt": n,
                                       "reasons": [f"false reproduction caught: {match.reason}"]})
            patcher.restore(self.repo, clean)
            feedback = (f"Attempt {n}: with your patch the test failed {stats.short()} "
                        f"(need >= {self.repro_threshold:.0%})."
                        + (f" The failure did not match CI: {match.reason}." if match and not match.same else "")
                        + f"\nYour diff was:\n```diff\n{attempt.diff}```\nLocal result:\n{self._local_summary(stats)}")
        return None, None, None

    def _fix(self, context: str, failure: Failure, report: Report, clean: patcher.Snapshot,
             repro_state: patcher.Snapshot):
        feedback = ""
        for n in range(1, self.max_attempts + 1):
            current_test = self.lang.test_context(self.repo, failure)
            prompt = (context + section("Reproducer (currently applied)", f"```diff\n{report.repro_diff}```")
                      + section("Test source WITH the reproducer applied (diff against this)", current_test)
                      + "\n" + self.lang.fix_task + "\n" + section("Feedback from your previous attempt", feedback))
            try:
                answer = self._ask(self.lang.fix_task, prompt, n)
            except LLMError as e:
                report.attempts.append(Attempt("fix", n, "llm_error", str(e)))
                break
            attempt, files = self._apply_llm_patch("fix", n, answer, True, report)
            report.attempts.append(attempt)
            if files is None:
                feedback = rejection_feedback(n, attempt)
                continue
            pre_fix = self._before
            with_repro = self._run("fix_with_repro", failure.nodeid, self.runs, StopRule.for_fix())
            attempt.stats.append(with_repro.to_dict())
            if with_repro.bad == 0:
                try:
                    patcher.remove_layer(self.repo, clean, repro_state)
                    self._event("repro_removed")
                except patcher.PatchError as e:
                    patcher.restore(self.repo, pre_fix)
                    patcher.restore(self.repo, repro_state)
                    attempt.outcome, attempt.detail = "apply_failed", str(e)
                    feedback = f"Attempt {n}: {e}"
                    continue
                without = self._run("fix_without_repro", failure.nodeid, self.runs, StopRule.for_fix())
                attempt.stats.append(without.to_dict())
                if without.bad == 0:
                    attempt.outcome = "accepted"
                    report.fix_with_repro, report.fix_without_repro = with_repro.to_dict(), without.to_dict()
                    return with_repro, without, explanation(answer)
                stage_msg = f"passed with the reproducer but failed {without.short()} WITHOUT it"
                restore_to = without
            else:
                stage_msg = f"still failed {with_repro.short()} with the reproducer applied"
                restore_to = with_repro
            attempt.outcome, attempt.detail = "still_failing", stage_msg
            patcher.restore(self.repo, pre_fix)
            patcher.restore(self.repo, repro_state)
            feedback = (f"Attempt {n}: your fix {stage_msg}.\nYour diff was:\n```diff\n{attempt.diff}```\n"
                        f"Local result:\n{self._local_summary(restore_to)}")
        return None


def rejection_feedback(n: int, attempt: Attempt) -> str:
    """Tell the LLM exactly what was refused and show its own diff, so the next try differs."""
    hint = ""
    if "only insert lines" in attempt.detail:
        hint = (" Do NOT modify existing lines (not even in library code). Only ADD new lines, e.g. a "
                "`monkeypatch`-style wrapper that slows a function down, an extra `sleep` at the racy "
                "point, or an environment/config setting, placed in the test function or file.")
    shown = f"{chr(10)}Your rejected diff was:{chr(10)}```diff{chr(10)}{attempt.diff}```" if attempt.diff else ""
    return f"Attempt {n} was rejected ({attempt.outcome}): {attempt.detail}.{hint}{shown}"


def llm_classify(llm: LLM, log_text: str) -> str:
    """Baseline for the benchmark: ask the LLM to classify the cause from the raw log."""
    from .config import CAUSE_LABELS
    prompt = CLASSIFY_TASK.format(keys=", ".join(CAUSE_LABELS),
                                  descriptions="\n".join(f"- {k}: {v}" for k, v in CAUSE_LABELS.items()),
                                  log=log_text[-6000:])
    answer = llm.complete("You are a precise classifier. Answer with one word.", prompt).strip().lower()
    for key in CAUSE_LABELS:
        if key in answer:
            return key
    return answer.split()[0] if answer else "?"


DECISIVE_GUIDE = (
    "Pick the ROOT cause, not the symptom. A timeout, a slow run or an elapsed-time assert is how most flaky tests "
    "fail, so it is evidence for `timing` only when the test itself depends on something finishing within a time "
    "window. If the time limit is hit because of a CPU/OS/memory/CI-machine difference, answer `environment`; "
    "because of a race on shared state between tasks, threads or workers, answer `concurrency`; because of "
    "unordered or random data, answer `nondeterminism`; because of connections or ports, answer `network`. "
    "The first key you write is scored on its own, so put the single best key first.\n")


def llm_pick_from_shortlist(llm: LLM, text: str, shortlist: list[str], decisive: bool = False) -> list[str]:
    """Hybrid triage: SIE's kNN vote proposes a shortlist; the LLM ranks it (and may still pick any other cause).
    With a compact `text` (key failure lines only) this costs a fraction of reading the whole log + test source.
    decisive=True adds `DECISIVE_GUIDE`, which asks for the root cause over the timeout symptom and stresses that
    rank 1 is scored alone (the SIE-hosted Qwen answered `timing` first for 20 of 26 cases without it)."""
    from .config import CAUSE_LABELS
    opts = "\n".join(f"- {k}: {CAUSE_LABELS[k]}" for k in shortlist)
    prompt = (f"A flaky test failed in CI.\n\nCI failure:\n{text[-8000:]}\n\n"
              f"An embedding search over this repo's labelled past failures suggests these causes, most likely first:\n"
              f"{opts}\n\nOther possible causes: {', '.join(k for k in CAUSE_LABELS if k not in shortlist)}.\n"
              + (DECISIVE_GUIDE if decisive else "")
              + "Answer with the three most likely keys, best first, comma-separated, and nothing else.")
    answer = llm.complete("You are a precise classifier. Answer with three comma-separated keys.", prompt).lower()
    found = sorted({k: answer.find(k) for k in CAUSE_LABELS if k in answer}.items(), key=lambda kv: kv[1])
    ranked = [k for k, _ in found]
    return ranked + [k for k in shortlist if k not in ranked] + [k for k in CAUSE_LABELS if k not in ranked and k not in shortlist]

def llm_rank_causes(llm: LLM, text: str, decisive: bool = False) -> list[str]:
    """Ask the LLM for the three most likely causes, best first (log + test source). decisive=True prepends
    `DECISIVE_GUIDE`; with no kNN shortlist in the prompt, this read stays independent of the SIE vote."""
    from .config import CAUSE_LABELS
    prompt = (CLASSIFY_TASK.format(keys=", ".join(CAUSE_LABELS),
                                   descriptions="\n".join(f"- {k}: {v}" for k, v in CAUSE_LABELS.items()),
                                   log=text[-8000:])
              .replace("Answer with exactly one key\nfrom this list and nothing else",
                       (DECISIVE_GUIDE if decisive else "")
                       + "Answer with the three most likely keys, best first, comma-separated,\n"
                       "from this list and nothing else"))
    answer = llm.complete("You are a precise classifier. Answer with three comma-separated keys.", prompt).lower()
    found = sorted({k: answer.find(k) for k in CAUSE_LABELS if k in answer}.items(), key=lambda kv: kv[1])
    ranked = [k for k, _ in found]
    return ranked + [k for k in CAUSE_LABELS if k not in ranked]
