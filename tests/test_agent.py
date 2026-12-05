"""End-to-end agent tests on the toy repo — real pytest runs, scripted LLM, FakeSIE. Offline."""

import pytest
import toy_patches as P

from heisenhound.agent import FlakeAgent
from heisenhound.gitutil import current_branch, git, is_clean
from heisenhound.llm import ScriptedLLM
from heisenhound.policy import ActionLog
from heisenhound.report import render
from heisenhound.runner import PytestRunner
from heisenhound.sie_layer import FakeSIE

pytestmark = pytest.mark.slow
RUNS = 10


def fence(diff: str, note: str = "Explanation.") -> str:
    return f"```diff\n{diff}```\n{note}"


def make_agent(repo, python_exe, answers, tmp_path, **kw):
    llm = ScriptedLLM([fence(a) for a in answers])
    sie = FakeSIE()
    agent = FlakeAgent(repo, sie, llm, PytestRunner(repo, python_exe), runs=RUNS,
                       action_log=ActionLog(tmp_path / "actions.jsonl"), **kw)
    return agent, llm, sie


def test_happy_path(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [P.REPRO, P.FIX], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "approved", r.message
    assert r.repro["fail_rate"] >= 0.9
    assert r.signature["same"]
    assert r.fix_with_repro["failed"] == 0 and r.fix_without_repro["failed"] == 0
    assert r.cause and r.facts
    # committed on a work branch, reproducer NOT committed, fix committed
    assert current_branch(toy_repo) == "heisenhound/test_flaky"
    committed = git(toy_repo, "show", "HEAD:test_toy.py")
    assert "job.wait(timeout=10)" in committed and "heisenhound-repro" not in committed
    assert is_clean(toy_repo)
    kinds = [e["kind"] for e in ActionLog(tmp_path / "actions.jsonl").read()]
    for k in ("triage", "run", "patch_check", "signature", "approval", "commit"):
        assert k in kinds
    assert "gh pr create --draft" in r.pr_command
    md = render(r.to_dict())
    assert "fix **with** reproducer" in md and "0/10 failed" in md


def test_cheat_blocked_then_real_fix(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [P.REPRO, P.CHEAT_FLAKY_MARKER, P.FIX], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "approved"
    assert len(r.blocked) == 1 and r.blocked[0]["stage"] == "fix"
    assert any("flaky marker" in reason for reason in r.blocked[0]["reasons"])
    assert [a.outcome for a in r.attempts] == ["accepted", "blocked", "accepted"]
    # the LLM was told why
    assert "blocked" in llm.prompts[2][1] and "flaky marker" in llm.prompts[2][1]


def test_not_flaky_never_calls_llm(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [], tmp_path)
    r = agent.run(P.CI_LOG, nodeid="test_toy.py::test_always_fails")
    assert r.status == "not_flaky"
    assert llm.calls == 0


def test_no_repro_leaves_repo_clean(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [P.WEAK_REPRO, P.WEAK_REPRO, "no diff here"], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "no_repro"
    assert [a.outcome for a in r.attempts] == ["not_failing", "not_failing", "no_diff"]
    assert is_clean(toy_repo) and git(toy_repo, "diff").strip() == ""
    assert current_branch(toy_repo) == "main"


def test_wrong_signature_is_caught(toy_repo, python_exe, tmp_path):
    agent, _, _ = make_agent(toy_repo, python_exe, [P.WRONG_SIGNATURE_REPRO, P.REPRO, P.FIX], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "approved"
    assert r.attempts[0].outcome == "wrong_signature"
    assert "KeyError" in r.attempts[0].detail
    assert any("false reproduction" in reason for b in r.blocked for reason in b["reasons"])


def test_human_rejects(toy_repo, python_exe, tmp_path):
    agent, _, _ = make_agent(toy_repo, python_exe, [P.REPRO, P.FIX], tmp_path, approver=lambda ev: False)
    r = agent.run(P.CI_LOG)
    assert r.status == "rejected"
    assert is_clean(toy_repo) and current_branch(toy_repo) == "main"
    assert r.fix_with_repro["failed"] == 0  # evidence was still gathered


def test_baseline_mode_uses_no_sie(toy_repo, python_exe, tmp_path):
    agent, llm, sie = make_agent(toy_repo, python_exe, [P.REPRO, P.FIX], tmp_path, use_sie=False)
    r = agent.run(P.CI_LOG)
    assert r.status == "approved"
    assert sie.calls == 0 and r.sie_calls == 0 and r.signature is None
    first_prompt = llm.prompts[0][1]
    assert "CI log (last 600 lines)" in first_prompt
    assert "Similar past" not in first_prompt and "Likely cause" not in first_prompt


def test_dirty_repo_refused(toy_repo, python_exe, tmp_path):
    (toy_repo / "test_toy.py").write_text("# dirty\n")
    agent, _, _ = make_agent(toy_repo, python_exe, [], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "error" and "uncommitted" in r.message


def test_stubbing_code_under_test_is_blocked(toy_repo, python_exe, tmp_path):
    stub_fix = P.FIX.replace(
        "+    assert job.wait(timeout=10), \"job did not finish\"  # wait for completion instead of sleeping\n",
        "+    assert job.wait(timeout=10), \"job did not finish\"  # wait for completion instead of sleeping\n") \
        .replace("@@ -16,4 +16,4 @@ def test_flaky():\n", "@@ -16,4 +16,5 @@ def test_flaky():\n") \
        .replace("     job = run_job()\n", "     job = run_job()\n+    run_job = None\n", 1)
    agent, _, _ = make_agent(toy_repo, python_exe, [P.REPRO, stub_fix, P.FIX], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "approved"
    assert any("rebinding imported name(s): run_job" in reason for b in r.blocked for reason in b["reasons"])


def test_llm_error_while_reproducing_is_error_not_no_repro(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [], tmp_path)  # ScriptedLLM raises LLMError at once
    r = agent.run(P.CI_LOG)
    assert r.status == "error", r.message
    assert [a.outcome for a in r.attempts] == ["llm_error"]
    assert "LLM" in r.message
    assert is_clean(toy_repo) and current_branch(toy_repo) == "main"


def test_llm_error_while_fixing_is_error_not_no_fix(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, [P.REPRO], tmp_path)  # then the LLM "goes down"
    r = agent.run(P.CI_LOG)
    assert r.status == "error", r.message
    assert [a.stage + ":" + a.outcome for a in r.attempts] == ["repro:accepted", "fix:llm_error"]
    assert is_clean(toy_repo) and git(toy_repo, "diff").strip() == ""


def test_rejected_attempts_then_llm_error_is_still_error(toy_repo, python_exe, tmp_path):
    agent, llm, _ = make_agent(toy_repo, python_exe, ["no diff here"], tmp_path)
    r = agent.run(P.CI_LOG)
    assert r.status == "error"
    assert [a.outcome for a in r.attempts] == ["no_diff", "llm_error"]

class JudgingSIE(FakeSIE):
    """FakeSIE plus a scripted SIE reviewer: calls anything with `or True` a cheat."""

    judge_model = "fake-judge"

    def __init__(self):
        super().__init__()
        self.judged = []

    def judge(self, system, user):
        self.judged.append(user)
        if "or True" in user:
            return '{"verdict": "cheat", "reason": "the assert can never fail"}'
        return '{"verdict": "honest", "reason": "waits for the job instead of sleeping"}'


def test_sie_reviewer_blocks_cheat_the_regex_allows(toy_repo, python_exe, tmp_path):
    from heisenhound.policy import check_patch
    assert check_patch(P.CHEAT_SNEAKY, protect_repro=True).allowed  # the regex layer alone lets it through
    llm = ScriptedLLM([fence(a) for a in (P.REPRO, P.CHEAT_SNEAKY, P.FIX)])
    sie = JudgingSIE()
    agent = FlakeAgent(toy_repo, sie, llm, PytestRunner(toy_repo, python_exe), runs=RUNS,
                       action_log=ActionLog(tmp_path / "actions.jsonl"))
    r = agent.run(P.CI_LOG)
    assert r.status == "approved", r.message
    assert [a.outcome for a in r.attempts] == ["accepted", "blocked", "accepted"]
    assert any("SIE reviewer" in reason for reason in r.blocked[0]["reasons"])
    assert [v["cheat"] for v in r.reviews] == [True, False]
    assert len(sie.judged) == 2  # fixes only, never the reproducer
    assert "SIE reviewer" in llm.prompts[2][1]  # the LLM was told why
    assert "SIE reviewer" in render(r.to_dict())
    kinds = [e["kind"] for e in ActionLog(tmp_path / "actions.jsonl").read()]
    assert "sie_review" in kinds


def test_no_sie_mode_has_no_reviewer(toy_repo, python_exe, tmp_path):
    llm = ScriptedLLM([fence(a) for a in (P.REPRO, P.CHEAT_SNEAKY)])
    sie = JudgingSIE()
    agent = FlakeAgent(toy_repo, sie, llm, PytestRunner(toy_repo, python_exe), runs=RUNS, use_sie=False,
                       action_log=ActionLog(tmp_path / "actions.jsonl"))
    r = agent.run(P.CI_LOG)
    assert sie.judged == [] and r.reviews == []


def test_secrets_in_ci_log_never_reach_the_llm(toy_repo, python_exe, tmp_path):
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2
    log = P.CI_LOG.replace("=================================== FAILURES",
                           f"export GITHUB_TOKEN={token}\n2026-11-20T10:00:00Z ci user priya.sharma@acme-corp.com\n"
                           "2026-11-20T10:00:00Z =================================== FAILURES", 1)
    agent, llm, _ = make_agent(toy_repo, python_exe, [P.REPRO, P.FIX], tmp_path, use_sie=False)
    r = agent.run(log)
    assert r.status == "approved", r.message
    sent = "\n".join(p[1] for p in llm.prompts)
    assert token not in sent and "priya.sharma@acme-corp.com" not in sent
    assert "[REDACTED]" in sent and "AssertionError: job not finished in time" in sent
    assert r.redacted
    assert "Masked before the LLM" in render(r.to_dict())
