import json
from pathlib import Path

import pytest
import toy_patches as P
from typer.testing import CliRunner

from heisenhound.agent import FlakeAgent
from heisenhound.bench import (Case, eval_e2e, eval_triage, load_cases, on_text, prior_classifier, sie_classifier,
                               write_summary)
from heisenhound.cli import app
from heisenhound.gitutil import head_sha
from heisenhound.llm import ScriptedLLM
from heisenhound.runner import PytestRunner
from heisenhound.sie_layer import FakeSIE

FIX = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parent.parent
# Cases given a failure log in v9. The cached-metric tests pin numbers measured on the 26 cases before
# that, so they leave these out (the v9 run itself uses all labelled cases).
ADDED_IN_V9 = {"get_partition", "mixing_clients_same_scheduler"}


def _pre_v9(labelled):
    return [c for c in labelled if c.id not in ADDED_IN_V9]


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


def test_cli_redact_offline(tmp_path):
    log = tmp_path / "ci.log"
    log.write_text("GITHUB_TOKEN=ghp_A1b2C3d4E5f6G7h8I9j0KlMnOpQrStUvWxYz12\nE   AssertionError: boom\n")
    r = CliRunner().invoke(app, ["redact", str(log), "--offline"])
    assert r.exit_code == 0, r.output
    assert "ghp_A1b2" not in r.output and "[REDACTED]" in r.output and "github token" in r.output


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


def test_fused_ties_are_broken_by_the_first_classifiers_rank():
    from heisenhound.bench import fused_classifier
    a = lambda c: ["timing", "network"]
    b = lambda c: ["network", "timing"]  # mirrored: both labels score 1/2 + 1/3
    assert fused_classifier(a, b)(None) == ["timing", "network"]
    assert fused_classifier(b, a)(None) == ["network", "timing"]
    # labels the first classifier doesn't rank follow in the order later classifiers list them
    assert fused_classifier(lambda c: [], lambda c: ["env", "net"], lambda c: ["net", "env"])(None) == ["env", "net"]


def test_fused_weights_must_match_classifiers():
    from heisenhound.bench import fused_classifier
    a = lambda c: ["timing"]
    with pytest.raises(ValueError, match="1 weights for 2 classifiers"):
        fused_classifier(a, a, weights=(1.0,))
    with pytest.raises(ValueError, match="3 weights for 2 classifiers"):
        fused_classifier(a, a, weights=(1.0, 1.0, 1.0))


def test_fused_counts_a_label_once_per_classifier():
    from heisenhound.bench import fused_classifier
    a = lambda c: ["timing", "timing", "network"]  # deduped: timing 1/2, network 1/3
    b = lambda c: ["network"]                       # network 1/2
    assert fused_classifier(a, b)(None) == ["network", "timing"]


def test_knn_without_labelled_cases_returns_default_order_without_sie_calls():
    from heisenhound.bench import knn_classifier
    from heisenhound.config import CAUSE_LABELS
    sie = FakeSIE()
    clf = knn_classifier(sie, [Case(id="x", nodeid="a.py::test_a", cause="not-a-label")])
    assert clf(Case(id="y", nodeid="b.py::test_b", cause="timing")) == list(CAUSE_LABELS)
    assert sie.calls == 0


def test_knn_equal_similarities_keep_case_order(tmp_path):
    from heisenhound.bench import knn_classifier
    q = _case(tmp_path, "q", BARE_FRAGMENT, cause="timing")
    first = _case(tmp_path, "first", BARE_FRAGMENT, cause="network")
    second = _case(tmp_path, "second", BARE_FRAGMENT, cause="environment")
    for _ in range(3):  # identical texts tie at similarity 1: the earlier case is the 1-NN
        assert knn_classifier(FakeSIE(), [q, first, second], k=1)(q)[0] == "network"


def test_keyword_classifier_abstains_when_nothing_matches():
    from heisenhound.bench import keyword_classifier
    from heisenhound.config import CAUSE_LABELS
    kw = keyword_classifier()
    assert kw("FAILED a.py::test_x - AssertionError\nE   assert 1 == 2") == []
    ranked = kw("OSError: [Errno 98] Address already in use")
    assert ranked[0] == "network" and sorted(ranked) == sorted(CAUSE_LABELS)
    # FakeSIE itself still returns every label (the agent relies on it)
    assert len(FakeSIE().classify_cause("assert 1 == 2")) == len(CAUSE_LABELS)


def test_failure_text_ignores_directories(tmp_path):
    (tmp_path / "logs").mkdir()
    assert Case(id="d", nodeid="a::b", cause="timing", failure_log="logs", base_dir=str(tmp_path)).failure_text() == ""


@pytest.mark.parametrize("body, match", [
    ("{id: a, nodeid: x::y, cause: timing}\n", "expected a list of cases, got dict"),
    ("- {id: a, nodeid: x::y, cause: timing}\n- just a string\n", "row 2 must be a mapping"),
    ("- {id: a, cause: timing}\n", r"row 1 \(id='a'\) is missing nodeid"),
    ("- {nodeid: x::y}\n", r"row 1 \(id='\?'\) is missing id, cause"),
])
def test_load_cases_rejects_malformed_rows(tmp_path, body, match):
    p = tmp_path / "cases.yaml"
    p.write_text(body)
    with pytest.raises(ValueError, match=match):
        load_cases(p)


@pytest.mark.parametrize("body, match", [
    ("- {id: a, nodeid: x::y, cause: timing}\n- {id: a, nodeid: x::z, cause: network}\n",
     r"row 2 repeats id 'a' \(first used in row 1\)"),
    ("- {id: 7, nodeid: x::y, cause: timing}\n- {id: '7', nodeid: x::z, cause: timing}\n",
     r"row 2 repeats id '7'"),  # ids compared as strings
    ("- {id: '  ', nodeid: x::y, cause: timing}\n", "row 1 has an empty id"),
    ("- {id: null, nodeid: x::y, cause: timing}\n", "row 1 has an empty id"),
])
def test_load_cases_rejects_duplicate_and_empty_ids(tmp_path, body, match):
    p = tmp_path / "cases.yaml"
    p.write_text(body)
    with pytest.raises(ValueError, match=match):
        load_cases(p)


def test_load_cases_reads_ids_as_strings(tmp_path):
    p = tmp_path / "cases.yaml"
    p.write_text("- {id: 7, nodeid: x::y, cause: timing}\n- {id: ' b ', nodeid: x::z, cause: timing}\n")
    assert [c.id for c in load_cases(p)] == ["7", "b"]


def test_blank_logs_are_not_labelled_cases(tmp_path):
    from heisenhound.bench import knn_classifier
    from heisenhound.config import CAUSE_LABELS
    blank = _case(tmp_path, "blank", "  \n\n\t\n", cause="network")
    res = eval_triage([blank], {"x": (lambda c: ["network"], None)})
    assert res["summary"]["x"]["n"] == 0 and res["rows"] == []
    sie = FakeSIE()
    assert knn_classifier(sie, [blank])(blank) == list(CAUSE_LABELS) and sie.calls == 0


@pytest.mark.parametrize("k", [0, -1])
def test_knn_rejects_k_below_one(tmp_path, k):
    from heisenhound.bench import knn_classifier
    with pytest.raises(ValueError, match="k must be >= 1"):
        knn_classifier(FakeSIE(), [_case(tmp_path, "a", BARE_FRAGMENT)], k=k)


class VecSIE:
    """Embeds each case's log to a fixed vector (looked up by a marker line), so sims are exact."""

    def __init__(self, vecs):
        self.vecs, self.calls = vecs, 0

    def embed(self, texts):
        import numpy as np
        self.calls += 1
        m = np.array([next(v for key, v in self.vecs.items() if key in t) for t in texts], dtype=float)
        return m / np.linalg.norm(m, axis=1, keepdims=True)


def _vec_cases(tmp_path):
    """query 'q' (timing) has one very close 'near' neighbour (network) and two moderately close
    'mid' neighbours (environment): sims 0.99 vs 0.80, 0.80."""
    import math
    def at(cos):
        return [cos, math.sqrt(1 - cos * cos), 0.0]
    spec = {"q": ("timing", [1.0, 0.0, 0.0]), "near": ("network", at(0.99)),
            "mid1": ("environment", at(0.80)), "mid2": ("environment", at(0.80))}
    cases = [_case(tmp_path, cid, f"FAILED a.py::test_{cid} - marker_{cid}\nE   marker_{cid}\n", cause=cause)
             for cid, (cause, _) in spec.items()]
    return cases, VecSIE({f"marker_{cid}": v for cid, (_, v) in spec.items()})


def test_knn_power_one_is_the_plain_similarity_vote(tmp_path):
    from heisenhound.bench import knn_classifier
    cases, sie = _vec_cases(tmp_path)
    q = cases[0]
    assert knn_classifier(sie, cases, k=3)(q) == knn_classifier(sie, cases, k=3, power=1.0)(q)
    assert knn_classifier(sie, cases, k=3)(q)[:2] == ["environment", "network"]  # 0.80+0.80 > 0.99


def test_knn_power_lets_the_closest_neighbour_win_top1_and_keeps_top3(tmp_path):
    from heisenhound.bench import knn_classifier
    cases, sie = _vec_cases(tmp_path)
    q = cases[0]
    sharp = knn_classifier(sie, cases, k=3, power=16)(q)
    assert sharp[:2] == ["network", "environment"]  # 0.99**16 = 0.85 > 2 * 0.80**16 = 0.06
    plain = knn_classifier(sie, cases, k=3)(q)
    assert set(sharp[:3]) == set(plain[:3])          # same top-3 labels, only the order changes


def test_knn_power_never_lets_negative_similarities_vote(tmp_path):
    from heisenhound.bench import knn_classifier
    cases, _ = _vec_cases(tmp_path)
    sie = VecSIE({"marker_q": [1, 0, 0], "marker_near": [-1, 0.01, 0], "marker_mid1": [0.1, 1, 0],
                  "marker_mid2": [0.1, 1, 0]})
    for power in (1, 2, 3, 0.5):  # even powers would turn -1 into +1 without the clip
        assert knn_classifier(sie, cases, k=3, power=power)(cases[0])[0] == "environment"


@pytest.mark.parametrize("power", [0, -1, float("nan")])
def test_knn_rejects_non_positive_power(tmp_path, power):
    from heisenhound.bench import knn_classifier
    with pytest.raises(ValueError, match="power must be > 0"):
        knn_classifier(FakeSIE(), [_case(tmp_path, "a", BARE_FRAGMENT)], power=power)


def test_fused_treats_none_output_as_no_ranking():
    from heisenhound.bench import fused_classifier
    assert fused_classifier(lambda c: None, lambda c: ["network", "timing"])(None) == ["network", "timing"]


# ---- bench.main guards (always offline, always into tmp dirs) ----

class Say:
    def __init__(self):
        self.lines = []

    def print(self, *a, **k):
        self.lines.append(" ".join(str(x) for x in a))

    def text(self):
        return "\n".join(self.lines)


@pytest.fixture
def offline_env(monkeypatch, tmp_path):
    """No .env, no SIE/LLM keys: bench.main can only use FakeSIE."""
    for var in ("SIE_API_KEY", "SIE_BASE_URL", "CLAUDE_API_KEY", "LLM_API_KEY", "GROQ_API_KEY", "TARGET_REPO"):
        monkeypatch.delenv(var, raising=False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


def _main(cases_yaml, out, **kw):
    from heisenhound import bench as B
    say = Say()
    kw.setdefault("repo", str(Path(out).parent / "no-such-repo"))
    res = B.main(cases_yaml, out=str(out), offline=True, console=say, **kw)
    return res, say


def test_main_rejects_unknown_mode_before_doing_anything(offline_env, tmp_path):
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="unknown mode 'triag'"):
        _main(toy_cases(tmp_path), out, mode="triag")
    assert not out.exists()


def test_main_only_strips_ids_and_rejects_unknown_ones(offline_env, tmp_path):
    cases = toy_cases(tmp_path)
    res, _ = _main(cases, tmp_path / "o1", only=" toy , port ")
    assert {r["case"] for r in res["triage"]["rows"]} <= {"toy", "port"}
    assert res["triage"]["summary"]["keyword baseline"]["n"] == 2
    with pytest.raises(ValueError, match="unknown case id\\(s\\) nope"):
        _main(cases, tmp_path / "o2", only="toy,nope")
    with pytest.raises(ValueError, match="names no case ids"):
        _main(cases, tmp_path / "o3", only=" , ")


def test_main_refuses_to_overwrite_results_without_flag(offline_env, tmp_path):
    cases = toy_cases(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "triage.json").write_text('{"keep": true}')
    with pytest.raises(FileExistsError, match="triage.json.*--overwrite"):
        _main(cases, out)
    assert (out / "triage.json").read_text() == '{"keep": true}'
    _main(cases, out, overwrite=True)
    assert "summary" in json.loads((out / "triage.json").read_text())


def test_main_default_out_is_guarded_too(offline_env, tmp_path, monkeypatch):
    from heisenhound import bench as B
    default = tmp_path / "default_results"
    default.mkdir()
    (default / "SUMMARY.md").write_text("committed")
    monkeypatch.setattr(B, "DEFAULT_OUT", str(default))
    with pytest.raises(FileExistsError, match="SUMMARY.md"):
        B.main(toy_cases(tmp_path), offline=True, console=Say(), repo=str(tmp_path / "nope"))
    assert (default / "SUMMARY.md").read_text() == "committed"


def test_main_skips_source_rows_when_repo_is_missing(offline_env, tmp_path):
    res, say = _main(toy_cases(tmp_path), tmp_path / "out", repo=str(tmp_path / "missing-repo"))
    names = set(res["triage"]["summary"])
    assert not any("log+test source" in n or "fusion" in n for n in names)
    assert "does not exist" in say.text() and "skipping the log+test source rows" in say.text()


def test_main_skips_source_rows_when_no_source_resolves(offline_env, tmp_path):
    not_a_repo = tmp_path / "plain_dir"
    not_a_repo.mkdir()
    res, say = _main(toy_cases(tmp_path), tmp_path / "out", repo=str(not_a_repo))
    assert not any("fusion" in n for n in res["triage"]["summary"])
    assert "no test source resolved" in say.text()


def test_main_warns_on_partial_source_coverage(offline_env, tmp_path, toy_repo):
    sha = head_sha(toy_repo)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "toy.log").write_text(P.CI_LOG)
    (tmp_path / "logs" / "port.log").write_text((FIX / "address_in_use.log").read_text())
    (tmp_path / "cases.yaml").write_text(f"""\
- {{id: toy, nodeid: test_toy.py::test_flaky, cause: timing, failure_log: logs/toy.log, parent_sha: {sha}}}
- {{id: port, nodeid: test_toy.py::test_missing, cause: network, failure_log: logs/port.log, parent_sha: {sha}}}
""")
    res, say = _main(tmp_path / "cases.yaml", tmp_path / "out", repo=str(toy_repo))
    assert "SIE kNN log+source + keywords (fusion)" in res["triage"]["summary"]
    assert "resolved for only 1/2 cases" in say.text()


def test_main_ignores_corrupt_sibling_json_and_does_not_rewrite_siblings(offline_env, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "retrieval.json").write_text("{not json")
    good_e2e = {"summary": {"without_sie": {m: 0 for m in ("cases", "verified_fixes", "llm_tokens_per_case",
                "repro_attempts_per_case", "fix_attempts_per_case", "seconds_per_case", "false_repro_caught")}},
                "rows": []}
    raw_e2e = json.dumps(good_e2e)  # compact on purpose: a rewrite would re-indent it
    (out / "e2e.json").write_text(raw_e2e)
    _, say = _main(toy_cases(tmp_path), out)
    assert "ignoring" in say.text() and "retrieval.json" in say.text()
    assert (out / "retrieval.json").read_text() == "{not json"  # left as is
    assert (out / "e2e.json").read_text() == raw_e2e            # not rewritten
    summary = (out / "SUMMARY.md").read_text(encoding="utf-8")
    assert "10b." in summary and "10d." in summary and "10c." not in summary
    assert (out / "triage.json").exists()


def test_main_ignores_sibling_json_with_wrong_shape(offline_env, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "retrieval.json").write_text('{"summary": {"dense": {"n": 1}}}')  # missing hit@3 / leaks
    _, say = _main(toy_cases(tmp_path), out)
    assert "ignoring" in say.text() and "KeyError" in say.text()


def test_cli_bench_reports_guard_errors(offline_env, tmp_path):
    cases = str(toy_cases(tmp_path))
    out = tmp_path / "out"
    r = CliRunner().invoke(app, ["bench", cases, "--mode", "nope", "--offline", "--out", str(out)])
    assert r.exit_code == 2 and "unknown mode" in r.output
    out.mkdir()
    (out / "triage.json").write_text("{}")
    r = CliRunner().invoke(app, ["bench", cases, "--offline", "--out", str(out)])
    assert r.exit_code == 2 and "--overwrite" in r.output


def test_load_cases_ignores_unknown_keys_and_base_dir(tmp_path):
    p = tmp_path / "cases.yaml"
    p.write_text("- {id: a, nodeid: x::y, cause: timing, extra: 1, base_dir: /elsewhere}\n")
    (case,) = load_cases(p)
    assert case.base_dir == str(tmp_path)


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


def test_fused_knn_power_and_weights_offline():
    from heisenhound.bench import load_cases, _labelled, knn_classifier, keyword_classifier, fused_classifier, on_text
    from heisenhound.sie_layer import FakeSIE

    labelled = _pre_v9(_labelled(load_cases("bench/cases.yaml")))
    knn = knn_classifier(FakeSIE(), labelled, k=5, power=16.0)
    kw = on_text(keyword_classifier())
    fn = fused_classifier(knn, kw, weights=(2.0, 1.0))
    top1 = sum(1 for c in labelled if fn(c)[:1] == [c.cause])
    top3 = sum(1 for c in labelled if c.cause in fn(c)[:3])
    assert top1 >= 8
    assert top3 >= 17

def test_cached_bge_m3_knn_beats_fakesie_baseline_offline():
    import json
    import sqlite3
    import numpy as np
    from heisenhound import config
    from heisenhound.bench import _labelled, knn_classifier
    from heisenhound.sie_layer import DiskCache, _content_tail, _normalize, MAX_EMBED_CHARS

    db_path = REPO_ROOT / ".heisenhound" / "cache" / "sie.sqlite"
    cases_path = REPO_ROOT / "bench" / "cases.yaml"
    if not db_path.exists() or not cases_path.exists():
        pytest.skip("cached sie.sqlite or bench/cases.yaml not available")

    con = sqlite3.connect(db_path)
    cache_map = {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM c").fetchall()}
    labelled = _pre_v9(_labelled(load_cases(cases_path)))

    class CachedOnlyEmbedder:
        calls = 0

        def embed(self, texts):
            rows = []
            for t in texts:
                k = DiskCache.key("embed", config.EMBED_MODEL, _content_tail(t or "", MAX_EMBED_CHARS))
                if k not in cache_map:
                    pytest.skip(f"missing cached embedding for {config.EMBED_MODEL}")
                rows.append(cache_map[k])
            return _normalize(np.asarray(rows, dtype=np.float32))

    knn3 = knn_classifier(CachedOnlyEmbedder(), labelled, k=3, power=32.0)
    top1 = sum(1 for c in labelled if knn3(c)[:1] == [c.cause])
    top3 = sum(1 for c in labelled if c.cause in knn3(c)[:3])
    assert top1 >= 10
    assert top3 >= 20


def _knn_reference(vecs, labels, own, k, power):
    """Plain-cosine kNN written independently of bench.knn_classifier, for parity checks."""
    import numpy as np
    from heisenhound.config import CAUSE_LABELS
    order_of = {c: i for i, c in enumerate(CAUSE_LABELS)}
    sims = vecs @ vecs[own]
    nbrs = [j for j in np.argsort(-sims, kind="stable") if j != own][:k]
    votes = {}
    for j in nbrs:
        votes[labels[j]] = votes.get(labels[j], 0.0) + max(float(sims[j]), 0.0) ** power
    ranked = sorted((c for c in votes if votes[c] > 0), key=lambda c: (-votes[c], order_of[c]))
    freq = {}
    for j, c in enumerate(labels):
        if j != own:
            freq[c] = freq.get(c, 0) + 1
    return ranked + sorted((c for c in CAUSE_LABELS if c not in ranked), key=lambda c: (-freq.get(c, 0), order_of[c]))


def _unit(rows):
    import numpy as np
    m = np.asarray(rows, dtype=float)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def test_knn_unused_slots_fill_by_label_frequency(tmp_path):
    from heisenhound.bench import knn_classifier
    spec = {"q": ("timing", [1, 0, 0]), "near": ("network", [0.99, 0.14, 0]),
            "e1": ("environment", [0, 1, 0]), "e2": ("environment", [0, 0, 1])}
    cases = [_case(tmp_path, cid, f"FAILED a.py::test_{cid} - marker_{cid}\n", cause=c) for cid, (c, _) in spec.items()]
    sie = VecSIE({f"marker_{cid}": v for cid, (_, v) in spec.items()})
    # k=1: only `near` votes. environment has 2 other cases, every other label 0 (timing's only case
    # is the held-out query), so environment must take slot 2 instead of label order's "timing".
    assert knn_classifier(sie, cases, k=1)(cases[0]) == [
        "network", "environment", "timing", "concurrency", "test_order", "resource_leak", "nondeterminism"]


def test_knn_hub_correction_demotes_the_hub_exactly(tmp_path):
    import numpy as np
    from heisenhound.bench import knn_classifier
    ids = ["q", "hub", "match", "o1", "o2"]
    labels = ["timing", "concurrency", "timing", "environment", "environment"]
    vecs = _unit([[1.0, 0.35, 0.0],    # q (held out)
                  [1.0, 0.0, 0.0],     # hub: close to q and to o1/o2
                  [0.75, 0.66, 0.0],   # true match: a bit less close to q, close to nothing else
                  [0.97, -0.05, 0.24],
                  [0.97, -0.05, -0.24]])
    cases = [_case(tmp_path, cid, f"FAILED a.py::test_{cid} - marker_{cid}\n", cause=lab)
             for cid, lab in zip(ids, labels)]
    sie = VecSIE({f"marker_{cid}": v for cid, v in zip(ids, vecs)})

    m = 1
    S = vecs @ vecs.T
    def r(j):  # mean of j's m closest cases, excluding j itself and the held-out query (index 0)
        return float(np.sort([S[j, x] for x in range(5) if x not in (j, 0)])[::-1][:m].mean())
    r_q = float(np.sort(S[0, 1:])[::-1][:m].mean())
    csls = {j: 2 * S[0, j] - r_q - r(j) for j in range(1, 5)}
    assert S[0, 1] > S[0, 2]          # plain cosine: the hub is the nearest neighbour ...
    assert csls[2] > csls[1]          # ... CSLS: the true match beats it
    assert max(csls, key=csls.get) == 2

    assert knn_classifier(sie, cases, k=1)(cases[0])[0] == "concurrency"
    assert knn_classifier(sie, cases, k=1, hub_correction=m)(cases[0])[0] == "timing"


def test_knn_hub_correction_none_is_plain_cosine(tmp_path):
    import numpy as np
    from heisenhound.bench import knn_classifier
    rng = np.random.default_rng(0)
    labels = ["timing", "timing", "concurrency", "environment", "environment", "network", "nondeterminism", "timing"]
    vecs = _unit(rng.normal(size=(len(labels), 6)))
    cases = [_case(tmp_path, f"c{i}", f"FAILED a.py::test_c{i} - marker_c{i}\n", cause=lab) for i, lab in enumerate(labels)]
    sie = VecSIE({f"marker_c{i}": v for i, v in enumerate(vecs)})
    for k, power in ((1, 1.0), (3, 1.0), (3, 32.0), (5, 2.0)):
        default = knn_classifier(sie, cases, k=k, power=power)
        none = knn_classifier(sie, cases, k=k, power=power, hub_correction=None)
        for i, c in enumerate(cases):
            assert none(c) == default(c) == _knn_reference(vecs, labels, i, k, power)


def test_knn_hub_correction_handles_unseen_queries_and_tiny_sets(tmp_path):
    from heisenhound.bench import knn_classifier
    from heisenhound.config import CAUSE_LABELS
    spec = {"a": ("timing", [1, 0]), "b": ("network", [0, 1])}
    cases = [_case(tmp_path, cid, f"FAILED a.py::test_{cid} - marker_{cid}\n", cause=c) for cid, (c, _) in spec.items()]
    new = _case(tmp_path, "new", "FAILED a.py::test_new - marker_new\n", cause="timing")
    sie = VecSIE({"marker_a": [1, 0], "marker_b": [0, 1], "marker_new": [0.9, 0.1]})
    clf = knn_classifier(sie, cases, k=1, hub_correction=5)  # m larger than the set
    assert sorted(clf(new)) == sorted(CAUSE_LABELS) and clf(new)[0] == "timing"
    assert sorted(clf(cases[0])) == sorted(CAUSE_LABELS)  # 1 other case: r(j) has nothing left, = 0


@pytest.mark.parametrize("m", [0, -2])
def test_knn_rejects_hub_correction_below_one(tmp_path, m):
    from heisenhound.bench import knn_classifier
    with pytest.raises(ValueError, match="hub_correction must be >= 1"):
        knn_classifier(FakeSIE(), [_case(tmp_path, "a", BARE_FRAGMENT)], hub_correction=m)


def test_knn_frequency_fill_and_hub_correction_offline(tmp_path):
    """Cached bge-m3 vectors of query_text() for the 26 labelled bench cases; any cache miss is an
    SIE call and fails the test. Uses a copy of the cache, so the real file is never written."""
    import shutil
    from heisenhound import config
    from heisenhound.bench import _labelled, knn_classifier
    from heisenhound.sie_layer import RealSIE

    db = REPO_ROOT / ".heisenhound" / "cache" / "sie.sqlite"
    cases_path = REPO_ROOT / "bench" / "cases.yaml"
    if not db.exists() or not cases_path.exists():
        pytest.skip("cached sie.sqlite or bench/cases.yaml not available")
    shutil.copy(db, tmp_path / "sie.sqlite")

    class NoNetwork:
        def __getattr__(self, name):
            raise AssertionError(f"cache miss: SIE.{name} would be called")

    sie = RealSIE(client=NoNetwork(), cache_path=tmp_path / "sie.sqlite")
    sie.embed_model = config.EMBED_MODEL  # BAAI/bge-m3, whatever .env says
    labelled = _pre_v9(_labelled(load_cases(cases_path)))
    if len(labelled) != 26:
        pytest.skip(f"expected the 26-case benchmark, found {len(labelled)}")
    try:
        sie.embed([c.query_text() for c in labelled])
    except AssertionError:
        pytest.skip("this machine's SIE cache has no bge-m3 vectors for the benchmark")

    def score(**kw):
        fn = knn_classifier(sie, labelled, **kw)
        return (sum(fn(c)[:1] == [c.cause] for c in labelled), sum(c.cause in fn(c)[:3] for c in labelled))

    def near(got, want):
        # Caches built on different machines hold slightly different bge-m3 vectors, which can flip one
        # near-tie at top-1 (seen: 9 vs 10 for plain k=5). Top-3 must match exactly; top-1 within one case.
        return abs(got[0] - want[0]) <= 1 and got[1] == want[1]

    assert near(score(k=5), (9, 18))
    assert near(score(k=3, power=32.0), (10, 20))
    assert near(score(k=3, power=32.0, hub_correction=5), (10, 21))
    assert near(score(k=5, hub_correction=5), (10, 22))
    # flat region, not a lucky point: neighbouring settings give the same numbers
    assert {score(k=k, power=p, hub_correction=m) for k in (5, 9) for p in (1.0, 32.0) for m in (5, 8)} == {(10, 22)}
    # the no-SIE prior already gets 22/26 top-3 on this label mix; top-1 is where kNN adds signal
    prior = prior_classifier(labelled)
    assert (sum(prior(c)[0] == c.cause for c in labelled), sum(c.cause in prior(c)[:3] for c in labelled)) == (0, 22)
    assert sie.calls == 0


def test_knn_large_power_keeps_tiny_positive_votes(tmp_path):
    """0.01 ** 200 underflows to 0.0; scores are scaled by the best one first, so `network` still wins
    instead of being dropped into the frequency fill behind `environment`."""
    import math
    from heisenhound.bench import knn_classifier
    assert 0.01 ** 200 == 0.0  # the failure mode being guarded
    spec = {"q": ("timing", [1, 0, 0]), "a": ("network", [0.01, math.sqrt(1 - 1e-4), 0]),
            "e1": ("environment", [-0.5, 0, math.sqrt(0.75)]), "e2": ("environment", [-0.5, 0, -math.sqrt(0.75)])}
    cases = [_case(tmp_path, cid, f"FAILED a.py::test_{cid} - marker_{cid}\n", cause=c) for cid, (c, _) in spec.items()]
    sie = VecSIE({f"marker_{cid}": v for cid, (_, v) in spec.items()})
    assert knn_classifier(sie, cases, k=3, power=200.0)(cases[0])[:2] == ["network", "environment"]
    assert knn_classifier(sie, cases, k=3, power=1.0)(cases[0])[:2] == ["network", "environment"]


def test_prior_classifier_is_leave_one_out_label_frequency(tmp_path):
    from heisenhound.config import CAUSE_LABELS
    causes = ["timing", "timing", "environment", "environment", "environment", "network"]
    cases = [_case(tmp_path, f"c{i}", BARE_FRAGMENT, cause=c) for i, c in enumerate(causes)]
    prior = prior_classifier(cases)
    # an environment case sees 2 environment, 2 timing, 1 network -> tie broken by CAUSE_LABELS order
    assert prior(cases[2])[:3] == ["timing", "environment", "network"]
    # the network case sees no other network case: network drops to 0 and ties with the unseen labels
    assert prior(cases[5]) == ["environment", "timing", "concurrency", "test_order", "resource_leak",
                               "network", "nondeterminism"]
    # a case outside the set sees every labelled case
    outsider = Case(id="new", nodeid="a::b", cause="timing")
    assert prior(outsider)[:3] == ["environment", "timing", "network"]
    assert sorted(prior(outsider)) == sorted(CAUSE_LABELS)
    assert prior_classifier([])(outsider) == list(CAUSE_LABELS)


def test_main_triage_reports_the_label_prior_row(offline_env, tmp_path):
    res, _ = _main(toy_cases(tmp_path), tmp_path / "out")
    row = res["triage"]["summary"]["label prior (leave-one-out, no SIE)"]
    assert row["n"] == 3 and row["llm_tokens"] == 0


def test_main_triage_adds_hub_corrected_knn_row_and_run_meta_without_repo(offline_env, tmp_path):
    res, say = _main(toy_cases(tmp_path), tmp_path / "out", repo=str(tmp_path / "missing-repo"))
    tri = res["triage"]
    assert "SIE kNN (FakeSIE)" in tri["summary"]  # unchanged plain row, comparable with old runs
    assert "SIE kNN, hub-corrected m=5 (FakeSIE)" in tri["summary"]
    meta = tri["meta"]
    assert meta["repo_found"] is False and meta["test_source_resolved"] == "0/3"
    assert "SIE kNN log+test source" in meta["skipped_rows"] and "does not exist" in meta["skip_reason"]
    assert meta["shortlist_source"] == "log-only kNN" and meta["llm"] is False
    assert not any(v for k, v in meta.items() if k in ("label", "labels", "cause"))  # no ground truth
    summary = (tmp_path / "out" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "MISSING" in summary and "Not comparable with runs that include them" in summary


def test_main_triage_meta_with_repo_has_both_source_rows(offline_env, tmp_path, toy_repo):
    sha = head_sha(toy_repo)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "toy.log").write_text(P.CI_LOG)
    (tmp_path / "logs" / "port.log").write_text((FIX / "address_in_use.log").read_text())
    (tmp_path / "cases.yaml").write_text(f"""\
- {{id: toy, nodeid: test_toy.py::test_flaky, cause: timing, failure_log: logs/toy.log, parent_sha: {sha}}}
- {{id: port, nodeid: test_toy.py::test_flaky, cause: network, failure_log: logs/port.log, parent_sha: {sha}}}
""")
    res, _ = _main(tmp_path / "cases.yaml", tmp_path / "out", repo=str(toy_repo))
    names = set(res["triage"]["summary"])
    assert {"SIE kNN log+test source (FakeSIE)", "SIE kNN log+test source, hub-corrected m=5 (FakeSIE)",
            "SIE kNN log+source + keywords (fusion)"} <= names
    meta = res["triage"]["meta"]
    assert meta["repo_found"] and meta["test_source_resolved"] == "2/2" and meta["skipped_rows"] == []
    assert meta["shortlist_source"] == "log+test source kNN"


def test_main_runs_source_free_llm_rows_when_repo_is_missing(offline_env, tmp_path, monkeypatch):
    from heisenhound import config, llm as llm_mod
    scripted = ScriptedLLM(["network, timing, concurrency"] * 30)
    monkeypatch.setattr(config.Settings, "has_llm", property(lambda self: True))
    monkeypatch.setattr(llm_mod, "make_llm", lambda settings: scripted)
    res, _ = _main(toy_cases(tmp_path), tmp_path / "out", repo=str(tmp_path / "missing"), llm_baseline=True)
    names = set(res["triage"]["summary"])
    model = getattr(scripted, "model", config.Settings().llm_model)
    assert f"LLM ranked, key lines only, no SIE ({model})" in names
    assert f"SIE kNN shortlist -> LLM, key lines only ({model})" in names
    assert not any("log + test source" in n or "log+test source, ranked" in n for n in names)
    meta = res["triage"]["meta"]
    assert meta["llm"] and "LLM log+test source, ranked" in meta["skipped_rows"]
    assert scripted.calls == 9  # raw-log, key lines, shortlist: 3 rows x 3 cases; nothing reads the repo


def test_main_warns_when_llm_baseline_has_no_llm(offline_env, tmp_path):
    _, say = _main(toy_cases(tmp_path), tmp_path / "out", llm_baseline=True)
    assert "no LLM is configured" in say.text()


def test_summary_renders_old_triage_json_without_meta(tmp_path):
    from heisenhound.bench import write_summary
    old = {"summary": {"x": {"n": 1, "top1": 1.0, "top3": 1.0, "ms_per_case": 0, "llm_tokens": 0}}, "rows": []}
    text = write_summary({"triage": old}, tmp_path).read_text(encoding="utf-8")
    assert "| x | 1 |" in text and "Run:" not in text


def test_decisive_shortlist_prompt_adds_root_cause_guide_only_when_asked():
    from heisenhound.agent import DECISIVE_GUIDE, llm_pick_from_shortlist
    plain, sharp = ScriptedLLM(["timing"]), ScriptedLLM(["environment, timing"])
    llm_pick_from_shortlist(plain, "TimeoutError", ["timing", "environment", "concurrency"])
    ranked = llm_pick_from_shortlist(sharp, "TimeoutError", ["timing", "environment", "concurrency"], decisive=True)
    assert DECISIVE_GUIDE not in plain.prompts[0][1]          # existing rows: prompt unchanged
    assert DECISIVE_GUIDE in sharp.prompts[0][1] and "ROOT cause" in sharp.prompts[0][1]
    assert ranked[:3] == ["environment", "timing", "concurrency"]
    for label in ("timing", "environment", "concurrency", "nondeterminism", "network"):
        assert f"`{label}`" in DECISIVE_GUIDE                  # names causes, never a test case


def test_memo_by_id_calls_the_llm_once_per_case():
    from heisenhound.bench import memo_by_id
    calls = []
    fn = memo_by_id(lambda c: calls.append(c.id) or ["timing", "network"])
    a, b = Case(id="a", nodeid="x::a", cause="timing"), Case(id="b", nodeid="x::b", cause="network")
    assert fn(a) == fn(a) == ["timing", "network"] and fn(b)
    fn(a).append("mutated")                                     # callers can't corrupt the cache
    assert fn(a) == ["timing", "network"] and calls == ["a", "b"]


def test_main_adds_hub_shortlist_decisive_and_fusion_rows_with_repo(offline_env, tmp_path, toy_repo, monkeypatch):
    from heisenhound import config, llm as llm_mod
    from heisenhound.agent import DECISIVE_GUIDE
    sha = head_sha(toy_repo)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "toy.log").write_text(P.CI_LOG)
    (tmp_path / "logs" / "port.log").write_text((FIX / "address_in_use.log").read_text())
    (tmp_path / "cases.yaml").write_text(f"""\
- {{id: toy, nodeid: test_toy.py::test_flaky, cause: timing, failure_log: logs/toy.log, parent_sha: {sha}}}
- {{id: port, nodeid: test_toy.py::test_flaky, cause: network, failure_log: logs/port.log, parent_sha: {sha}}}
""")
    scripted = ScriptedLLM(["network, timing, concurrency"] * 40)
    monkeypatch.setattr(config.Settings, "has_llm", property(lambda self: True))
    monkeypatch.setattr(llm_mod, "make_llm", lambda settings: scripted)
    res, _ = _main(tmp_path / "cases.yaml", tmp_path / "out", repo=str(toy_repo), llm_baseline=True)
    s = res["triage"]["summary"]
    model = getattr(scripted, "model", config.Settings().llm_model)
    dec = f"SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source ({model})"
    fus = f"SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) ({model})"
    old = f"SIE kNN shortlist -> LLM, log + test source ({model})"
    assert {dec, fus, old} <= set(s)                            # existing shortlist row kept
    assert s[fus]["llm_tokens"] == 0 and s[dec]["llm_tokens"] > 0
    # decisive guide: the shortlisted decisive row + the independent decisive row, 2 cases each
    assert sum(DECISIVE_GUIDE in p[1] for p in scripted.prompts) == 2 * 2
    assert scripted.calls == 7 * 2                              # 7 LLM-calling rows x 2 cases (fusions: 0)
    assert res["triage"]["meta"]["decisive_shortlist_source"] == "log+test source kNN, hub-corrected m=5"


def test_summary_md_is_utf8_without_bom(tmp_path):
    from heisenhound.bench import write_summary
    tri = {"summary": {"x": {"n": 1, "top1": 1.0, "top3": 1.0, "ms_per_case": 0, "llm_tokens": 0},
                       "majority_class": {"n": 1, "label": "timing", "top1": 1.0}}, "rows": []}
    raw = write_summary({"triage": tri}, tmp_path).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert "| — | 0 | 0 |".encode("utf-8") in raw and "â€”".encode("utf-8") not in raw


def test_llm_rank_causes_decisive_adds_guide_and_no_shortlist():
    from heisenhound.agent import DECISIVE_GUIDE, llm_rank_causes
    plain, sharp = ScriptedLLM(["timing"]), ScriptedLLM(["environment, timing"])
    llm_rank_causes(plain, "TimeoutError in test_x")
    assert llm_rank_causes(sharp, "TimeoutError in test_x", decisive=True)[:2] == ["environment", "timing"]
    assert DECISIVE_GUIDE not in plain.prompts[0][1]                 # existing ranked row unchanged
    assert DECISIVE_GUIDE in sharp.prompts[0][1]
    assert "embedding search" not in sharp.prompts[0][1]             # independent of the kNN shortlist


def test_main_v5_fusion_rows_reuse_llm_answers(offline_env, tmp_path, toy_repo, monkeypatch):
    from heisenhound import config, llm as llm_mod
    sha = head_sha(toy_repo)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "toy.log").write_text(P.CI_LOG)
    (tmp_path / "logs" / "port.log").write_text((FIX / "address_in_use.log").read_text())
    (tmp_path / "cases.yaml").write_text(f"""\
- {{id: toy, nodeid: test_toy.py::test_flaky, cause: timing, failure_log: logs/toy.log, parent_sha: {sha}}}
- {{id: port, nodeid: test_toy.py::test_flaky, cause: network, failure_log: logs/port.log, parent_sha: {sha}}}
""")
    scripted = ScriptedLLM(["network, timing, concurrency"] * 40)
    monkeypatch.setattr(config.Settings, "has_llm", property(lambda self: True))
    monkeypatch.setattr(llm_mod, "make_llm", lambda settings: scripted)
    res, _ = _main(tmp_path / "cases.yaml", tmp_path / "out", repo=str(toy_repo), llm_baseline=True)
    s, rows = res["triage"]["summary"], res["triage"]["rows"]
    model = getattr(scripted, "model", config.Settings().llm_model)
    ind = f"LLM log+test source, ranked, decisive, no shortlist ({model})"
    fus = [f"SIE hub kNN m=5 + {x} (RRF 1:1, reuses its answers) ({model})"
           for x in ("independent decisive LLM", "LLM ranked", "kNN-shortlist LLM")]
    assert ind in s and s[ind]["llm_tokens"] > 0
    for f in fus:
        assert s[f]["llm_tokens"] == 0
        assert all(r["predicted"][0] in {"network", "timing", "concurrency", "environment"}
                   for r in rows if r["classifier"] == f)
    for old in (f"LLM log+test source, ranked ({model})", f"SIE kNN shortlist -> LLM, log + test source ({model})"):
        assert s[old]["llm_tokens"] > 0                                  # existing rows still pay for their calls
    bal = f"SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) ({model})"
    assert bal in s and s[bal]["llm_tokens"] == 0
    kwrow = f"SIE hub kNN m=5 + kNN-shortlist LLM + keywords (RRF 1:1:0.35) ({model})"
    assert kwrow in s and s[kwrow]["llm_tokens"] == 0
    gated = f"SIE hub kNN m=5 + kNN-shortlist LLM + keywords only on disagreement ({model})"
    assert gated in s and s[gated]["llm_tokens"] == 0
    four = f"SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked + keywords (RRF 2:1:1:0.35) ({model})"
    assert four in s and s[four]["llm_tokens"] == 0
    vetoed = (f"SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked + keywords, timing vote vetoed by 2 of 3 "
              f"LLM reads (RRF 2:1:1:0.35) ({model})")
    assert vetoed in s and s[vetoed]["llm_tokens"] == 0
    for corr in (f"SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF 2:1:1), timing first only if 2 of 3 "
                 f"LLM reads agree ({model})",
                 f"SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked + keywords (RRF 2:1:1:0.35), timing first "
                 f"only if 2 of 3 LLM reads agree ({model})"):
        assert corr in s and s[corr]["llm_tokens"] == 0
    assert scripted.calls == 7 * 2                                       # the vetoed row reuses cached answers
    assert scripted.calls == 7 * 2                                       # gated row adds no LLM calls
    assert scripted.calls == 7 * 2                                       # the balanced row adds no LLM calls


def test_balanced_fusion_weights_sie_like_both_llm_reads_together():
    from heisenhound.bench import fused_classifier
    hub = lambda c: ["environment", "timing", "concurrency"]
    sl = rk = lambda c: ["timing", "environment", "concurrency"]
    # 1:1:1: timing 1/3+1/2+1/2 = 1.33 beats environment 1/2+1/3+1/3 = 1.17, so two agreeing LLM reads
    # outvote the kNN. 2:1:1: both score 5/3 exactly and the tie goes to the first classifier (hub kNN).
    assert fused_classifier(hub, sl, rk)(None)[0] == "timing"
    assert fused_classifier(hub, sl, rk, weights=(2.0, 1.0, 1.0))(None)[0] == "environment"


def test_keyword_voter_breaks_hub_llm_ties_but_cannot_outvote_an_agreement():
    from heisenhound.bench import KEYWORD_W, fused_classifier
    hub = lambda c: ["environment", "timing", "concurrency"]
    llm = lambda c: ["timing", "environment", "concurrency"]
    kw_timing = lambda c: ["timing", "concurrency"]
    no_kw = lambda c: []                                          # keyword_classifier abstains on no match
    # mirrored hub/LLM rankings tie exactly; without keywords the tie goes to hub kNN
    assert fused_classifier(hub, llm, no_kw, weights=(1, 1, KEYWORD_W))(None)[0] == "environment"
    assert fused_classifier(hub, llm, kw_timing, weights=(1, 1, KEYWORD_W))(None)[0] == "timing"
    # when hub and LLM agree, a 0.35 keyword vote for another label can't flip rank 1
    agree = lambda c: ["environment", "timing", "concurrency"]
    kw_conc = lambda c: ["concurrency"]
    assert fused_classifier(hub, agree, kw_conc, weights=(1, 1, KEYWORD_W))(None)[0] == "environment"


def test_agreement_gated_fusion_uses_keywords_only_on_disagreement():
    from heisenhound.bench import KEYWORD_W, agreement_gated_fusion, fused_classifier
    hub = lambda c: ["environment", "timing", "concurrency"]
    llm_disagree = lambda c: ["timing", "environment", "concurrency"]
    llm_agree = lambda c: ["environment", "concurrency", "timing"]
    kw = lambda c: ["timing", "nondeterminism"]
    # disagreement at rank 1: identical to the ungated 1:1:w fusion (keywords break the tie)
    assert agreement_gated_fusion(hub, llm_disagree, kw, KEYWORD_W)(None) == \
        fused_classifier(hub, llm_disagree, kw, weights=(1, 1, KEYWORD_W))(None)
    assert agreement_gated_fusion(hub, llm_disagree, kw, KEYWORD_W)(None)[0] == "timing"
    # agreement: keywords ignored entirely. Here both main voters rank concurrency 2nd (2/3); a keyword
    # vote for timing would lift timing to 1/4 + 1/4 + 0.35/2 = 0.675 and push concurrency to 3rd.
    hub2 = lambda c: ["environment", "concurrency", "timing"]
    gated = agreement_gated_fusion(hub2, llm_agree, kw, KEYWORD_W)(None)
    assert gated == fused_classifier(hub2, llm_agree)(None)
    assert gated[:3] == ["environment", "concurrency", "timing"]
    ungated = fused_classifier(hub2, llm_agree, kw, weights=(1, 1, KEYWORD_W))(None)
    assert ungated[:3] == ["environment", "timing", "concurrency"]    # the reshuffle the gate prevents
    # empty rankings never count as agreement
    assert agreement_gated_fusion(lambda c: [], llm_agree, kw, KEYWORD_W)(None)[0] in {"environment", "timing"}


def test_v9_logs_are_wired_in_and_carry_no_diagnosis_prose():
    from heisenhound.bench import _labelled
    cases = {c.id: c for c in _labelled(load_cases(REPO_ROOT / "bench" / "cases.yaml"))}
    assert ADDED_IN_V9 <= set(cases)
    assert cases["get_partition"].cause == "nondeterminism"
    for cid in ADDED_IN_V9:
        lines = cases[cid].failure_text().splitlines()
        assert lines[0].startswith("# source: ")
        assert not [l for l in lines[1:] if l.startswith("# ")]   # header only; no human explanation
        assert cases[cid].query_text().strip()                     # parses into something classifiable


def test_two_one_one_plus_keywords_only_tips_an_exact_tie():
    from heisenhound.bench import KEYWORD_W, fused_classifier
    hub = lambda c: ["environment", "timing", "concurrency"]
    sl = rk = lambda c: ["timing", "environment", "concurrency"]
    # 2:1:1 alone: environment 2/2+1/3+1/3 = 5/3 ties timing 2/3+1/2+1/2 = 5/3, and the tie goes to hub kNN
    assert fused_classifier(hub, sl, rk, weights=(2, 1, 1))(None)[0] == "environment"
    # a keyword vote for timing (0.35/2) breaks that exact tie ...
    w = (2, 1, 1, KEYWORD_W)
    assert fused_classifier(hub, sl, rk, lambda c: ["timing"], weights=w)(None)[0] == "timing"
    # ... but can't overturn a clear 2:1:1 lead (hub and one Qwen read agree on environment)
    rk_env = lambda c: ["environment", "timing", "concurrency"]
    assert fused_classifier(hub, sl, rk_env, lambda c: ["timing"], weights=w)(None)[0] == "environment"


def test_eval_triage_rows_keep_the_full_ranking_for_exact_replays(tmp_path):
    a = _case(tmp_path, "a", BARE_FRAGMENT, cause="network")
    full = ["timing", "environment", "concurrency", "network", "nondeterminism"]
    (row,) = eval_triage([a], {"x": (lambda c: list(full), None)})["rows"]
    assert row["predicted"] == full[:3] and row["ranked"] == full
    assert row["top1"] is False and row["top3"] is False        # scores still use the top 3 only


def test_guarded_voter_abstains_only_on_a_contested_timing_first_vote():
    from heisenhound.bench import guarded_voter
    kw_t = lambda c: ["timing", "network"]
    kw_n = lambda c: ["network", "timing"]
    net, tim, empty = (lambda c: ["network"]), (lambda c: ["timing"]), (lambda c: [])
    assert guarded_voter(kw_t, (net, net, tim), need=2)(None) == []                  # 2 of 3 disagree: abstain
    assert guarded_voter(kw_t, (net, tim, tim), need=2)(None) == ["timing", "network"]  # only 1 disagrees
    assert guarded_voter(kw_t, (net, empty, empty), need=2)(None) == ["timing", "network"]  # empty != disagree
    assert guarded_voter(kw_n, (net, net, net), need=2)(None) == ["network", "timing"]  # not timing first
    assert guarded_voter(lambda c: [], (net, net), need=1)(None) == []
    assert guarded_voter(lambda c: None, (net, net), need=1)(None) == []
    with pytest.raises(ValueError, match="need must be >= 1"):
        guarded_voter(kw_t, (net,), need=0)


def test_vetoed_keyword_vote_restores_the_label_it_pushed_out_of_top3():
    from heisenhound.bench import KEYWORD_W, fused_classifier, guarded_voter
    hub = lambda c: ["timing", "environment", "concurrency"]      # weight 2: 1, 2/3, 1/2
    sl = lambda c: ["timing", "environment", "nondeterminism"]    # weight 1: 1/2, 1/3, 1/4
    rk = lambda c: ["network", "timing", "environment"]           # weight 1: 1/2, 1/3, 1/4
    kw = lambda c: ["timing", "network"]                          # weight 0.35: 0.175, 0.1167
    w = (2.0, 1.0, 1.0, KEYWORD_W)
    # with keywords: network 1/2 + 0.35/3 = 0.617 beats concurrency 2/4 = 0.5 for rank 3
    assert fused_classifier(hub, sl, rk, kw, weights=w)(None)[:3] == ["timing", "environment", "network"]
    # judges ranked/root-cause/independent say network, timing, network: 2 of 3 disagree, keywords abstain;
    # network 0.5 then ties concurrency 0.5 and the tie goes to hub kNN's order (concurrency)
    judges = (rk, lambda c: ["timing"], lambda c: ["network"])
    vetoed = fused_classifier(hub, sl, rk, guarded_voter(kw, judges, need=2), weights=w)(None)
    assert vetoed[:3] == ["timing", "environment", "concurrency"]
    assert vetoed[0] == fused_classifier(hub, sl, rk, kw, weights=w)(None)[0]   # rank 1 unchanged


def test_corroborated_first_swaps_unsupported_timing_and_keeps_top3():
    from heisenhound.bench import corroborated_first
    fused = lambda c: ["timing", "environment", "concurrency", "network"]
    t, e, n = (lambda c: ["timing"]), (lambda c: ["environment"]), (lambda c: [])
    # 2 of 3 judges say timing: timing keeps rank 1
    assert corroborated_first(fused, (t, t, e), need=2)(None) == ["timing", "environment", "concurrency", "network"]
    # 1 of 3: ranks 1-2 swap, the rest and the top-3 set are unchanged
    out = corroborated_first(fused, (t, e, e), need=2)(None)
    assert out == ["environment", "timing", "concurrency", "network"] and set(out[:3]) == set(fused(None)[:3])
    # empty judge rankings give no support
    assert corroborated_first(fused, (t, n, n), need=2)(None)[0] == "environment"
    # other labels at rank 1 are never touched
    conc = lambda c: ["concurrency", "timing"]
    assert corroborated_first(conc, (e, e, e), need=2)(None) == ["concurrency", "timing"]
    assert corroborated_first(lambda c: ["timing"], (e,), need=1)(None) == ["timing"]   # nothing to swap with
    assert corroborated_first(lambda c: None, (e,), need=1)(None) == []
    with pytest.raises(ValueError, match="need must be >= 1"):
        corroborated_first(fused, (t,), need=0)


def test_stored_rankings_replay_a_fusion_exactly(tmp_path):
    from heisenhound.bench import fused_classifier, replay_classifier, stored_rankings
    a, b = _case(tmp_path, "a", BARE_FRAGMENT, cause="timing"), _case(tmp_path, "b", BARE_FRAGMENT, cause="network")
    hub = lambda c: {"a": ["environment", "timing", "concurrency", "network"],
                     "b": ["network", "timing", "environment", "concurrency"]}[c.id]
    llm = lambda c: {"a": ["timing", "environment", "network", "concurrency"],
                     "b": ["timing", "network", "concurrency", "environment"]}[c.id]
    live = fused_classifier(hub, llm, weights=(2.0, 1.0))
    res = eval_triage([a, b], {"hub": (hub, None), "llm": (llm, None), "fused": (live, None)})
    saved = json.loads(json.dumps(res))                                   # what triage.json holds
    R = stored_rankings(saved)
    replay = fused_classifier(replay_classifier(R["hub"]), replay_classifier(R["llm"]), weights=(2.0, 1.0))
    for c in (a, b):
        assert replay(c) == R["fused"][c.id] == live(c)


def test_stored_rankings_refuse_rows_without_full_ranking():
    from heisenhound.bench import stored_rankings
    with pytest.raises(ValueError, match="no full 'ranked' list"):
        stored_rankings({"rows": [{"classifier": "x", "case": "a", "predicted": ["timing"]}]})


def test_committed_v13_rows_replay_exactly_and_v12_is_refused():
    """Replays the best committed v13 row from its saved component rankings with the same functions the live
    run used. Data-only: no SIE or LLM calls, and no dependence on this machine's cache."""
    from heisenhound.bench import (KEYWORD_W, corroborated_first, fused_classifier, replay_classifier,
                                   stored_rankings)
    base = REPO_ROOT / "bench" / "results_experiments"
    v13, v12 = base / "triage_sie_llm_v13" / "triage.json", base / "triage_sie_llm_v12" / "triage.json"
    if not v13.exists():
        pytest.skip("v13 results not in this checkout")
    R = stored_rankings(json.loads(v13.read_text(encoding="utf-8")))
    pick = lambda p: next(n for n in R if n.startswith(p))
    cl = lambda p: replay_classifier(R[pick(p)])
    hub, sl, rk = cl("SIE kNN log+test source, hub"), cl("SIE kNN shortlist -> LLM, log"), cl("LLM log+test source, ranked (")
    dec, ind, kw = cl("SIE hub kNN m=5 shortlist -> LLM, decisive"), cl("LLM log+test source, ranked, decisive"), cl("keyword baseline")
    row = pick("SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked + keywords (RRF 2:1:1:0.35), timing first")
    replay = corroborated_first(fused_classifier(hub, sl, rk, kw, weights=(2.0, 1.0, 1.0, KEYWORD_W)), (rk, dec, ind), need=2)
    assert len(R[row]) == 28
    assert all(replay(Case(id=c, nodeid="x::y", cause="timing")) == R[row][c] for c in R[row])
    if v12.exists():
        with pytest.raises(ValueError, match="no full 'ranked' list"):
            stored_rankings(json.loads(v12.read_text(encoding="utf-8")))


@pytest.mark.parametrize("raw, want", [
    (r"C:\Users\someone\AppData\Local\Temp\hh_distributed", "hh_distributed"),
    ("/home/someone/work/distributed/", "distributed"),
    ("../distributed", "distributed"),
    ("distributed", "distributed"),
    ("", None),
    (None, None),
])
def test_portable_path_keeps_only_the_last_component(raw, want):
    from heisenhound.bench import portable_path
    assert portable_path(raw) == want


def test_saved_results_carry_no_local_repo_path(offline_env, tmp_path):
    missing = tmp_path / "someone" / "private" / "distributed"
    res, _ = _main(toy_cases(tmp_path), tmp_path / "out", repo=str(missing))
    meta = res["triage"]["meta"]
    assert meta["repo"] == "distributed" and "private" not in meta["skip_reason"]
    for f in ("triage.json", "SUMMARY.md"):
        text = (tmp_path / "out" / f).read_text(encoding="utf-8")
        assert "private" not in text and "someone" not in text
    assert "repo `distributed` MISSING" in (tmp_path / "out" / "SUMMARY.md").read_text(encoding="utf-8")


def test_summary_of_an_old_run_with_a_full_path_shows_only_the_folder(tmp_path):
    from heisenhound.bench import write_summary
    tri = {"summary": {"x": {"n": 1, "top1": 1.0, "top3": 1.0, "ms_per_case": 0, "llm_tokens": 0}}, "rows": [],
           "meta": {"sie": "FakeSIE", "repo": r"C:\Users\someone\Temp\hh_distributed", "repo_found": True,
                    "test_source_resolved": "1/1", "llm": False, "shortlist_source": "log-only kNN"}}
    text = write_summary({"triage": tri}, tmp_path).read_text(encoding="utf-8")
    assert "repo `hh_distributed` found" in text and "someone" not in text


def test_cli_bench_rejects_unknown_only_ids_with_exit_2(offline_env, tmp_path):
    out = tmp_path / "out"
    r = CliRunner().invoke(app, ["bench", str(toy_cases(tmp_path)), "--offline", "--out", str(out), "--only", "toy,nope"])
    assert r.exit_code == 2 and "unknown case id" in r.output and "nope" in r.output
    assert not out.exists()                                       # nothing written on a bad argument


def test_cli_report_renders_a_saved_report(tmp_path):
    from heisenhound.agent import Report
    p = tmp_path / "report.json"
    p.write_text(json.dumps(Report(nodeid="a.py::test_x", status="no_repro", message="not confident").to_dict()),
                 encoding="utf-8")
    r = CliRunner().invoke(app, ["report", "--path", str(p)])
    assert r.exit_code == 0, r.output
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "a.py::test_x" in md and "no_repro" in md and "not confident" in md


@pytest.mark.parametrize("content, msg", [
    (None, "no report at"),
    ("{not json", "is not a Heisenhound report.json"),
    ('{"status": "no_repro"}', "is not a Heisenhound report.json"),     # JSON, but not a report
])
def test_cli_report_fails_cleanly_on_missing_or_bad_input(tmp_path, content, msg):
    p = tmp_path / "report.json"
    if content is not None:
        p.write_text(content, encoding="utf-8")
    r = CliRunner().invoke(app, ["report", "--path", str(p)])
    assert r.exit_code == 2 and msg in r.output
    assert not (tmp_path / "report.md").exists()
