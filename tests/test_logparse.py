from pathlib import Path

from heisenhound.logparse import (
    Failure,
    clean_lines,
    normalize_nodeid,
    parse_log,
    summarize_counts,
)

FIX = Path(__file__).parent / "fixtures"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def test_clean_lines_strips_ansi_and_timestamps():
    lines = clean_lines("2026-11-20T10:00:00.123Z \x1b[31mFAILED\x1b[0m x")
    assert lines == ["FAILED x"]


def test_clean_lines_strips_gh_cli_prefix():
    raw = "tests (3.12)\tRun tests\t2026-11-20T10:00:00.1234567Z FAILED a.py::t - E"
    assert clean_lines(raw) == ["FAILED a.py::t - E"]


def test_gha_log_with_ansi_parsed():
    fails = parse_log(read("gha_timeout.log"))
    assert len(fails) == 1
    f = fails[0]
    assert f.nodeid == "distributed/tests/test_steal.py::test_steal_twice"
    assert f.test_name == "test_steal_twice"
    assert f.test_file == "distributed/tests/test_steal.py"
    assert f.exception == "TimeoutError"
    assert f.error_lines[0].startswith("asyncio.exceptions.TimeoutError: Test timeout after 30s")
    assert ("distributed/utils_test.py", 1102, "") in f.frames
    assert "Captured stderr" not in "\n".join(f.error_lines)


def test_short_tb_and_dotted_exception():
    (f,) = parse_log(read("comm_closed.log"))
    assert f.exception == "CommClosedError"
    assert f.frames[-1] == ("distributed/comm/tcp.py", 142, "convert_stream_closed_error")
    sig = f.signature_text()
    assert sig.startswith("test_mixing_clients_same_scheduler :: CommClosedError ::")
    assert "0x" not in sig and ":142" not in sig  # line numbers are not part of the signature


def test_repeat_ids_collapse_and_setup_error():
    fails = parse_log(read("address_in_use.log"))
    ids = [f.nodeid for f in fails]
    assert ids == [
        "distributed/tests/test_scheduler.py::test_dashboard_host",
        "distributed/tests/test_scheduler.py::test_retire_workers_n",
    ]
    assert fails[0].exception == "OSError"
    assert "Address already in use" in fails[0].error_lines[0]
    err = fails[1]
    assert err.kind == "error"
    assert err.exception == "AssertionError"
    assert err.frames[-1][2] == "check_thread_leak"


def test_no_dedupe_keeps_each_repeat():
    fails = parse_log(read("address_in_use.log"), dedupe=False)
    assert len(fails) == 3


def test_two_failures_get_their_own_sections():
    raw = """\
=================================== FAILURES ===================================
___________________________________ test_a ____________________________________
a.py:3: in test_a
    assert x == 1
E   assert 2 == 1
___________________________________ test_b ____________________________________
a.py:9: in test_b
    raise ValueError("bad")
E   ValueError: bad
=========================== short test summary info ============================
FAILED a.py::test_a - assert 2 == 1
FAILED a.py::test_b - ValueError: bad
============================== 2 failed in 0.01s ===============================
"""
    a, b = parse_log(raw)
    assert (a.test_name, a.exception, a.error_lines) == ("test_a", "AssertionError", ["assert 2 == 1"])
    assert (b.test_name, b.exception, b.error_lines) == ("test_b", "ValueError", ['ValueError: bad'])


def test_class_based_test_section_matching():
    raw = """\
______________________________ TestFoo.test_bar ______________________________
x.py:5: in test_bar
    1/0
E   ZeroDivisionError: division by zero
=========================== short test summary info ============================
FAILED x.py::TestFoo::test_bar - ZeroDivisionError: division by zero
"""
    (f,) = parse_log(raw)
    assert f.exception == "ZeroDivisionError" and f.frames


def test_sections_without_summary_fallback():
    raw = "____ test_q ____\nq.py:1: in test_q\nE   KeyError: 'x'\n"
    (f,) = parse_log(raw)
    assert f.nodeid == "test_q" and f.exception == "KeyError"


def test_normalize_nodeid():
    assert normalize_nodeid("a.py::t[3-30]") == "a.py::t"
    assert normalize_nodeid("a.py::t[tcp-3-30]") == "a.py::t[tcp]"
    assert normalize_nodeid("a.py::t[tcp]") == "a.py::t[tcp]"


def test_summarize_counts():
    assert summarize_counts("3 failed, 27 passed in 12.3s") == {
        "failed": 3, "passed": 27, "error": 0, "skipped": 0, "rerun": 0}
    assert summarize_counts(read("gha_timeout.log")) == {
        "failed": 1, "passed": 412, "error": 0, "skipped": 9, "rerun": 0}
    assert summarize_counts(read("address_in_use.log"))["error"] == 1


def test_failure_roundtrip():
    (f,) = parse_log(read("comm_closed.log"))
    assert Failure.from_dict(f.to_dict()) == f


def test_real_ci_log_from_distributed_issue():
    """Real failure pasted in dask/distributed#4957 (long tb format, gen_cluster wrapper)."""
    fails = parse_log(read("real_ci_steal_twice.log"))
    names = {f.test_name for f in fails}
    assert "test_steal_twice" in names
    f = next(f for f in fails if f.test_name == "test_steal_twice")
    assert f.exception and f.error_lines


def test_bare_fragment_becomes_unnamed_failure():
    (f,) = parse_log(read("real_fragment.log"))
    assert f.nodeid == "" and f.exception == "AssertionError"
    assert "HeapSet" in f.error_lines[0]


def test_explicit_nodeid_wins_over_short_section_title():
    from heisenhound.agent import FlakeAgent
    raw = "____ test_comp ____\nt.py:3: in test_comp\nE   assert 2 == 1\n"
    f = FlakeAgent._pick_failure(parse_log(raw), "distributed/tests/test_client.py::test_comp")
    assert f.nodeid == "distributed/tests/test_client.py::test_comp" and f.exception == "AssertionError"
