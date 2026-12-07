import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "fetch_failures", Path(__file__).resolve().parent.parent / "scripts" / "fetch_failures.py")
ff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ff)

TB = ("```\n_____ test_spans _____\nTraceback (most recent call last):\n  File \"x.py\", line 3, in test_spans\n"
      "    assert a == b\nAssertionError: assert 1 == 2\n```")
OTHER = ("```\n_____ test_unrelated _____\nTraceback (most recent call last):\n  File \"y.py\", line 9, in t\n"
         "    raise TimeoutError\nTimeoutError: deadline exceeded after 30 s on the CI worker\n```")


def test_test_name_of_strips_path_and_params():
    assert ff.test_name_of("distributed/tests/test_spans.py::test_spans[a-b]") == "test_spans"
    assert ff.test_name_of("") == ""


def test_comment_blocks_must_name_the_failing_test_and_drop_prose():
    bodies = ["I think this is a race on the scheduler, see below.\n" + TB, OTHER, "no code here"]
    blocks = ff.comment_failure_blocks(bodies, "test_spans")
    assert len(blocks) == 1 and "AssertionError" in blocks[0]
    assert "race on the scheduler" not in blocks[0]          # the human diagnosis never enters the log
    assert ff.comment_failure_blocks(bodies, "test_absent") == []
    assert ff.comment_failure_blocks(bodies, "") == []


def test_get_comments_uses_the_cache_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "RAW", tmp_path)
    (tmp_path / "comments-123.json").write_text('["cached body"]', encoding="utf-8")
    monkeypatch.setattr(ff.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    assert ff.get_comments("dask/distributed", 123) == ["cached body"]


def test_write_log_stores_lf_only(tmp_path):
    # GitHub bodies use CRLF; on Windows write_text re-expanded them to CR-CR-LF (bench/logs/get_partition.log)
    out = tmp_path / "case.log"
    ff.write_log(out, "https://github.com/o/r/pull/1", "E   assert 1 == 2\r\nnext line\rlast line")
    assert out.read_bytes() == b"# source: https://github.com/o/r/pull/1\nE   assert 1 == 2\nnext line\nlast line\n"


SRC = "def test_get_partition(c, s):\n    result = f()\n    assert_frame_equal(expected, result)\n"
BLOCK = ("```\n>           assert_frame_equal(expected, result)\n\ndistributed\\shuffle\\tests\\test_shuffle_extension.py:279:\n"
         "E   AssertionError: DataFrame.index are different\nE   [left]:  Int64Index([3, 3, 7])\n```")


def test_block_matches_by_test_file_and_prefix_source_lines():
    f = "distributed/shuffle/tests/test_shuffle_extension.py"
    assert ff.comment_failure_blocks([BLOCK], "test_get_partition", f, SRC)            # file + source line
    assert not ff.comment_failure_blocks([BLOCK], "test_get_partition", f, "")         # no source: name only
    assert not ff.comment_failure_blocks([BLOCK], "test_get_partition", "x/other.py", SRC)  # wrong file
    other_src = "def test_get_partition(c, s):\n    assert x == y\n"
    assert not ff.comment_failure_blocks([BLOCK], "test_get_partition", f, other_src)  # line not in the test
    with_placeholder = BLOCK.replace("E   AssertionError", ">   ???\nE   AssertionError")
    assert ff.comment_failure_blocks([with_placeholder], "test_get_partition", f, SRC)  # `???` is ignored
    no_marker = BLOCK.replace(">           ", "            ")
    assert not ff.comment_failure_blocks([no_marker], "test_get_partition", f, SRC)    # needs a `>` line
