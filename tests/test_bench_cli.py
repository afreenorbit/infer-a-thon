from pathlib import Path

import pytest
import toy_patches as P
from typer.testing import CliRunner

from heisenhound.agent import FlakeAgent
from heisenhound.bench import (Case, eval_e2e, eval_triage, load_cases, on_text, sie_classifier,
                               write_summary)
from heisenhound.cli import app
from heisenhound.gitutil import head_sha
from heisenhound.llm import ScriptedLLM
from heisenhound.runner import PytestRunner
from heisenhound.sie_layer import FakeSIE

FIX = Path(__file__).parent / "fixtures"


def toy_cases(tmp_path) -> Path:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "toy.log").write_text(P.CI_LOG)
    (logs / "port.log").write_text((FIX / "address_in_use.log").read_text())
    (logs / "comm.log").write_text((FIX / "comm_closed.log").read_text())
    (tmp_path / "cases.yaml").write_text("""\
- {id: toy, nodeid: test_toy.py::test_flaky, cause: timing, failure_log: logs/toy.log, reproducible_here: true}
- {id: port, nodeid: distributed/tests/test_scheduler.py::test_dashboard_host, cause: network, failure_log: logs/port.log}
- {id: comm, nodeid: distributed/tests/test_client.py::test_mixing_clients_same_scheduler, cause: concurrency, failure_log: logs/comm.log}
""")
    return tmp_path / "cases.yaml"


def test_load_cases_and_query_text(tmp_path):
    cases = load_cases(toy_cases(tmp_path))
    assert [c.id for c in cases] == ["toy", "port", "comm"]
    assert "AssertionError" in cases[0].query_text()
    assert "test_dashboard_host" in cases[1].query_text()


def test_triage_bench_and_summary(tmp_path):
    cases = load_cases(toy_cases(tmp_path))
    res = eval_triage(cases, {"fake": (on_text(sie_classifier(FakeSIE())), None)})
    s = res["summary"]["fake"]
    assert s["n"] == 3 and 0 <= s["top1"] <= s["top3"] <= 1
    assert len(res["rows"]) == 3
    path = write_summary({"triage": res}, tmp_path / "out")
    text = path.read_text()
    assert "top-1" in text and "| fake | 3 |" in text and "majority" in text


@pytest.mark.slow
def test_e2e_bench_with_and_without_sie(tmp_path, toy_repo, python_exe):
    cases = [c for c in load_cases(toy_cases(tmp_path)) if c.reproducible_here]
    cases[0].parent_sha = head_sha(toy_repo)

    def factory(case: Case, use_sie: bool):
        llm = ScriptedLLM([f"```diff\n{P.REPRO}```", f"```diff\n{P.FIX}```"])
        return FlakeAgent(toy_repo, FakeSIE(), llm, PytestRunner(toy_repo, python_exe), runs=5,
                          use_sie=use_sie, commit=False)

    res = eval_e2e(cases, toy_repo, factory)
    assert [r["status"] for r in res["rows"]] == ["approved", "approved"]
    assert res["summary"]["with_sie"]["verified_fixes"] == 1
    assert res["summary"]["without_sie"]["verified_fixes"] == 1
    text = write_summary({"e2e": res}, tmp_path / "out").read_text()
    for col in ("verified_fixes", "llm_tokens_per_case", "false_repro_caught", "with_sie", "without_sie"):
        assert col in text


def test_cli_triage_offline(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no index, no .env here
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    monkeypatch.delenv("SIE_BASE_URL", raising=False)
    result = CliRunner().invoke(app, ["triage", str(FIX / "address_in_use.log"), "--offline", "--json"])
    assert result.exit_code == 0, result.output
    assert '"exception": "OSError"' in result.output
    assert '"cause": "network"' in result.output


def test_cli_policy_commands(tmp_path):
    r = CliRunner().invoke(app, ["check-cmd", "git push origin main"])
    assert r.exit_code == 2 and "BLOCKED" in r.output
    diff = tmp_path / "cheat.diff"
    diff.write_text(P.CHEAT_FLAKY_MARKER)
    r = CliRunner().invoke(app, ["check-patch", str(diff)])
    assert r.exit_code == 2 and "flaky marker" in r.output


def test_knn_classifier_leave_one_out(tmp_path):
    from heisenhound.bench import knn_classifier
    cases = load_cases(toy_cases(tmp_path))
    clf = knn_classifier(FakeSIE(), cases, k=2)
    ranked = clf(cases[0])
    assert ranked[0] in {"network", "concurrency"}  # never its own label via itself
    assert len(ranked) == 7


BARE_FRAGMENT = """\
# source: https://example.invalid/pr/1
async def test_remove_replicas_while_computing(c, s, *workers):
>       s.request_remove_replicas(
            w.address, [fut.key for fut in futs], stimulus_id="x"
        )
            ts: TaskState = parent._tasks[key]
>               assert len(ts._who_has) > 1
E               AssertionError
"""

CHAINED = """\
Traceback (most recent call last):
  File "C:\\Users\\someone\\wt\\distributed\\utils.py", line 1927, in wait_for
    async with asyncio.timeout(timeout):
               ~~~~~~~~~~~~~~~^^^^^^^^^
TimeoutError
The above exception was the direct cause of the following exception:
_________________________ test_workspace_concurrency __________________________
E   AssertionError: assert 0 >= (0.5 * 1200)
"""


def _case(tmp_path, cid, log, cause="concurrency", nodeid="distributed/tests/test_worker.py::test_x"):
    (tmp_path / f"{cid}.log").write_text(log, encoding="utf-8")
    return Case(id=cid, nodeid=nodeid, cause=cause, failure_log=f"{cid}.log", base_dir=str(tmp_path))


def test_clue_text_adds_nodeid_and_traceback_clues_but_query_text_is_unchanged(tmp_path):
    case = _case(tmp_path, "rr", BARE_FRAGMENT,
                 nodeid="distributed/tests/test_worker.py::test_remove_replicas_while_computing")
    q = case.query_text()
    assert q.startswith("FAILED  - AssertionError")  # cache key for SIE stays as it was
    clue = case.clue_text()
    assert clue.startswith("FAILED distributed/tests/test_worker.py::test_remove_replicas_while_computing"
                           " - AssertionError")
    assert "\nCLUES:\n" in clue
    assert "> s.request_remove_replicas(" in clue and "> assert len(ts._who_has) > 1" in clue


def test_clue_text_python_frames_code_lines_and_chained_exceptions(tmp_path):
    case = _case(tmp_path, "ws", CHAINED, cause="environment")
    clue = case.clue_text()
    assert "wt/distributed/utils.py:1927: in wait_for" in clue  # machine prefix dropped
    assert "    async with asyncio.timeout(timeout):" in clue
    assert "^^^" not in clue  # caret markers are not code
    assert "\nTimeoutError" in clue.split("CLUES:")[1]


def test_clue_text_keeps_a_parsed_nodeid_and_adds_nothing_redundant(tmp_path):
    cases = load_cases(toy_cases(tmp_path))
    port = cases[1]
    clue = port.clue_text()
    assert clue.startswith(port.query_text().splitlines()[0])  # parsed id kept, not replaced
    assert clue.count("FAILED ") == port.query_text().count("FAILED ")
    for line in clue.split("CLUES:\n", 1)[1].splitlines() if "CLUES:" in clue else []:
        assert line.strip() not in port.query_text()


def test_knn_leave_one_out_is_keyed_by_case_id_not_text(tmp_path):
    """Two cases with identical text: each must be classified by its twin, never by itself."""
    from heisenhound.bench import knn_classifier
    a = _case(tmp_path, "a", BARE_FRAGMENT, cause="timing")
    b = _case(tmp_path, "b", BARE_FRAGMENT, cause="network")
    other = _case(tmp_path, "o", CHAINED, cause="environment")
    assert a.query_text() == b.query_text()
    clf = knn_classifier(FakeSIE(), [a, b, other], k=1)
    assert clf(a)[0] == "network"  # b's label: a is excluded, b is the identical neighbour
    assert clf(b)[0] == "timing"   # a's label (the old text lookup let b vote for itself)


def test_eval_triage_passes_cases_so_duplicate_texts_do_not_collide(tmp_path):
    a = _case(tmp_path, "a", BARE_FRAGMENT, cause="timing")
    b = _case(tmp_path, "b", BARE_FRAGMENT, cause="network")
    res = eval_triage([a, b], {"by_id": (lambda c: {"a": ["timing"], "b": ["network"]}[c.id], None)})
    assert res["summary"]["by_id"]["top1"] == 1.0


def test_llm_context_classifier_is_keyed_by_case_id(tmp_path, monkeypatch):
    from heisenhound.bench import llm_context_classifier
    a = _case(tmp_path, "a", BARE_FRAGMENT, cause="timing")
    b = _case(tmp_path, "b", BARE_FRAGMENT, cause="network")
    monkeypatch.setattr(Case, "context_text", lambda self, repo, max_src=2500: f"context of {self.id}")
    llm = ScriptedLLM(["timing", "network"])
    clf = llm_context_classifier(llm, [a, b], repo=None)
    clf(a), clf(b)
    assert "context of a" in llm.prompts[0][1] and "context of b" in llm.prompts[1][1]


def test_fused_classifier_combines_ranks():
    from heisenhound.bench import fused_classifier
    a = lambda t: ["timing", "network", "environment"]
    b = lambda t: ["network", "environment", "timing"]
    assert fused_classifier(a, b)("x")[0] == "network"
    assert fused_classifier(a, b, weights=(3.0, 1.0))("x")[0] == "timing"


def test_llm_rank_causes_keeps_answer_order_and_fills_the_rest():
    from heisenhound.agent import llm_rank_causes
    from heisenhound.config import CAUSE_LABELS
    llm = ScriptedLLM(["network, timing, concurrency"])
    ranked = llm_rank_causes(llm, "E   OSError: [Errno 98] Address already in use\nTEST SOURCE:\nasync def test_x(): ...")
    assert ranked[:3] == ["network", "timing", "concurrency"]
    assert sorted(ranked) == sorted(CAUSE_LABELS)
    assert "three most likely keys" in llm.prompts[0][1] and "TEST SOURCE" in llm.prompts[0][1]


def test_test_source_comes_from_the_pre_fix_commit(toy_repo):
    from heisenhound.bench import source_at
    from heisenhound.gitutil import git
    sha = head_sha(toy_repo)
    src = source_at(toy_repo, sha, "test_toy.py", "test_flaky")
    assert src.lstrip().startswith(("def test_flaky", "@")) and "test_flaky" in src
    (Path(toy_repo) / "test_toy.py").write_text("def test_flaky():\n    assert 'the fix'\n")
    git(toy_repo, "commit", "-qam", "fix")
    assert "the fix" not in source_at(toy_repo, sha, "test_toy.py", "test_flaky")  # never leaks the fix
    case = Case(id="t", nodeid="test_toy.py::test_flaky", cause="timing", parent_sha=sha)
    assert case.test_source(toy_repo) == src
    assert source_at(toy_repo, sha, "nope.py", "test_flaky") == ""
