from pathlib import Path

import numpy as np
import pytest

from heisenhound.config import CAUSE_LABELS, Settings
from heisenhound.sie_layer import FakeSIE, RealSIE, cosine, make_sie

FIX = Path(__file__).parent / "fixtures"


def test_fake_facts_find_exception_and_timeout():
    facts = FakeSIE().extract_facts((FIX / "gha_timeout.log").read_text())
    assert "TimeoutError" in facts["exception type"]
    assert "30s" in facts["timeout value"]
    assert "test_steal_twice" in facts["test name"]


def test_fake_classify_ranks_network_for_address_in_use():
    ranked = FakeSIE().classify_cause("OSError: [Errno 98] Address already in use")
    assert ranked[0].cause == "network"
    assert {c.cause for c in ranked} == set(CAUSE_LABELS)


def _scores(text):
    return {c.cause: c.score for c in FakeSIE().classify_cause(text)}


def test_keywords_match_whole_tokens_not_substrings():
    # slowinc / TaskState / waiting / import used to count as timing / concurrency / network hits
    assert all(s == 0 for s in _scores("slowinc TaskState waiting import transport").values())
    s = _scores("too slow; task state changed while we wait")
    assert s["timing"] > 0 and s["concurrency"] > 0


def test_keyword_stems_and_punctuation_edges():
    from heisenhound.sie_layer import keyword_pattern
    assert keyword_pattern("interleav*").search("interleaving tasks")
    assert keyword_pattern("leak*").search("thread leaked")
    assert not keyword_pattern("leak*").search("check_thread_leak")  # inside an identifier
    assert keyword_pattern("nondetermin*").search("nondeterministic order")
    assert keyword_pattern("pollut*").search("polluted config")
    assert keyword_pattern("set(").search("reset() then set(x)")
    assert not keyword_pattern("set(").search("reset(x)")
    assert keyword_pattern("errno 98").search("oserror: [errno 98] address already in use")
    assert not keyword_pattern("port").search("import report")


def test_keywords_count_presence_not_frequency():
    s = _scores("timeout timeout timeout timeout race")
    assert s["timing"] == s["concurrency"] == 0.5


def test_fake_embed_unit_vectors_and_identity():
    sie = FakeSIE()
    m = sie.embed(["a timeout in gen_cluster", "a timeout in gen_cluster", "address in use"])
    assert np.allclose(np.linalg.norm(m, axis=1), 1.0)
    assert cosine(m[0], m[1]) == pytest.approx(1.0)
    assert cosine(m[0], m[2]) < 0.9


def test_fake_rerank_puts_overlapping_doc_first():
    ranked = FakeSIE().rerank("port already in use", ["docs typo fix", "pick a free port, address in use"])
    assert ranked[0][0] == 1


def test_fake_counts_calls():
    sie = FakeSIE()
    sie.extract_facts("x"); sie.embed(["x"])
    assert sie.calls == 2


def test_make_sie_falls_back_to_fake():
    assert isinstance(make_sie(Settings()), FakeSIE)
    assert isinstance(make_sie(Settings(sie_base_url="http://x"), offline=True), FakeSIE)


class StubClient:
    """Mimics sie_sdk.SIEClient result shapes, so RealSIE parsing is tested offline."""

    def __init__(self):
        self.n = 0

    def extract(self, model, item, labels):
        self.n += 1
        if "gliclass" in model:
            return {"classifications": [{"label": labels[4], "score": 0.9}, {"label": labels[0], "score": 0.2}]}
        return {"entities": [{"label": "exception type", "text": "OSError", "score": 0.95},
                             {"label": "port number", "text": "8787", "score": 0.2}]}

    def encode(self, model, items):
        self.n += 1
        return [{"dense": np.arange(1, 5, dtype=np.float32) * (i + 1)} for i, _ in enumerate(items)]

    def score(self, model, query, items):
        self.n += 1
        return {"scores": [{"item_id": "1", "score": 0.8, "rank": 0}, {"item_id": "0", "score": 0.1, "rank": 1}]}


def test_realsie_parses_shapes_and_caches(tmp_path):
    client = StubClient()
    sie = RealSIE(client=client, cache_path=tmp_path / "c.sqlite")
    assert sie.extract_facts("OSError at :8787") == {"exception type": ["OSError"]}  # low score dropped
    assert sie.classify_cause("x")[0].cause == "network"
    m = sie.embed(["a", "b"])
    assert m.shape == (2, 4) and np.allclose(np.linalg.norm(m, axis=1), 1)
    assert sie.rerank("q", ["d0", "d1"])[0] == (1, 0.8)
    assert sie.calls == 4
    # second time everything comes from the cache
    sie.extract_facts("OSError at :8787"); sie.embed(["a", "b"]); sie.rerank("q", ["d0", "d1"])
    assert sie.calls == 4 and client.n == 4 and sie.cache_hits >= 4


def test_realsie_without_cache_calls_every_time():
    # cache_path=None turns the disk cache off (live traces must show real calls, not cache hits)
    client = StubClient()
    sie = RealSIE(client=client, cache_path=None)
    sie.rerank("q", ["d0", "d1"]); sie.rerank("q", ["d0", "d1"])
    assert client.n == 2 and sie.calls == 2 and sie.cache_hits == 0


def test_realsie_cache_persists_on_disk_and_separates_models(tmp_path, monkeypatch):
    monkeypatch.delenv("SIE_RERANK_MODEL", raising=False)
    db = tmp_path / "sie.sqlite"
    first, second, other = StubClient(), StubClient(), StubClient()
    want = RealSIE(client=first, cache_path=db).rerank("q", ["d0", "d1"])
    again = RealSIE(client=second, cache_path=db)             # a new process reuses the file
    assert again.rerank("q", ["d0", "d1"]) == want and second.n == 0 and again.cache_hits == 1
    monkeypatch.setenv("SIE_RERANK_MODEL", "other/reranker")  # another model never gets this model's scores
    changed = RealSIE(client=other, cache_path=db)
    changed.rerank("q", ["d0", "d1"])
    assert other.n == 1 and changed.calls == 1 and changed.cache_hits == 0


def test_realsie_classify_empty_text_makes_no_call(tmp_path):
    class ExplodingClient:
        def extract(self, *a, **k):
            raise AssertionError("SIE must not be called for empty text")

    sie = RealSIE(client=ExplodingClient(), cache_path=tmp_path / "c.sqlite")
    for text in ("", " ", " \n\t  ", None):
        assert sie.classify_cause(text) == []
    assert sie.calls == 0


def test_realsie_classify_trailing_whitespace_tail_uses_real_content(tmp_path):
    from heisenhound.sie_layer import MAX_EXTRACT_CHARS
    seen = []

    class RecordingClient(StubClient):
        def extract(self, model, item, labels):
            seen.append(item["text"])
            return super().extract(model, item, labels)

    sie = RealSIE(client=RecordingClient(), cache_path=tmp_path / "c.sqlite")
    text = "OSError: Address already in use" + " " * (MAX_EXTRACT_CHARS + 50)
    assert sie.classify_cause(text)[0].cause == "network"
    assert seen and seen[0].strip() == "OSError: Address already in use"


class ExplodingClient:
    """Fails the test if RealSIE makes any SIE call."""

    def __getattr__(self, name):
        raise AssertionError(f"SIE.{name} must not be called")


def test_realsie_extract_facts_blank_text_makes_no_call(tmp_path):
    sie = RealSIE(client=ExplodingClient(), cache_path=tmp_path / "c.sqlite")
    for text in ("", "   \n\t", None):
        assert sie.extract_facts(text) == {}
    assert sie.calls == 0


def test_realsie_embed_blank_items_get_zero_rows_and_are_not_sent(tmp_path):
    sent = []

    class Rec(StubClient):
        def encode(self, model, items):
            sent.append([i["text"] for i in items])
            return super().encode(model, items)

    m = RealSIE(client=Rec(), cache_path=tmp_path / "c.sqlite").embed(["", "a", "  \n", "b"])
    assert sent == [["a", "b"]]
    assert m.shape == (4, 4)
    assert np.allclose(m[0], 0) and np.allclose(m[2], 0)
    assert np.allclose(np.linalg.norm(m[[1, 3]], axis=1), 1)


def test_realsie_embed_only_blank_texts_raises(tmp_path):
    sie = RealSIE(client=ExplodingClient(), cache_path=tmp_path / "c.sqlite")
    with pytest.raises(ValueError, match="all 2 texts are empty"):
        sie.embed(["", "  "])
    assert sie.embed([]).shape == (0, 0)


def test_realsie_embed_vector_count_mismatch_names_both_counts(tmp_path):
    class Short(StubClient):
        def encode(self, model, items):
            return [{"dense": [1.0, 0.0]}]

    with pytest.raises(ValueError, match="returned 1 vectors for 2 texts"):
        RealSIE(client=Short(), cache_path=tmp_path / "c.sqlite").embed(["a", "b"])


def test_realsie_rerank_blank_query_scores_zero_without_call(tmp_path):
    sie = RealSIE(client=ExplodingClient(), cache_path=tmp_path / "c.sqlite")
    assert sie.rerank("", ["d0", "d1"]) == [(0, 0.0), (1, 0.0)]
    assert sie.rerank("  \n", ["d0"]) == [(0, 0.0)]
    assert sie.rerank("", []) == []
    assert sie.calls == 0


def test_realsie_classify_missing_score_defaults_to_zero(tmp_path):
    class NoScore(StubClient):
        def extract(self, model, item, labels):
            return {"classifications": [{"label": labels[4]}, {"label": labels[0], "score": 0.3}]}

    ranked = RealSIE(client=NoScore(), cache_path=tmp_path / "c.sqlite").classify_cause("x")
    assert [(c.cause, c.score) for c in ranked] == [("timing", 0.3), ("network", 0.0)]


def test_fake_extract_facts_none_is_empty_text():
    assert FakeSIE().extract_facts(None) == {}


def test_realsie_rerank_does_not_send_blank_docs(tmp_path):
    sent = []

    class Rec(StubClient):
        def score(self, model, query, items):
            sent.append([(i["id"], i["text"]) for i in items])
            return {"scores": [{"item_id": i["id"], "score": 0.7} for i in items]}

    sie = RealSIE(client=Rec(), cache_path=tmp_path / "c.sqlite")
    ranked = sie.rerank("port in use", ["", "pick a free port", None, "  "])
    assert sent == [[("1", "pick a free port")]]  # original index kept as id
    assert ranked == [(1, 0.7), (0, 0.0), (2, 0.0), (3, 0.0)]


def test_realsie_rerank_only_blank_docs_makes_no_call(tmp_path):
    sie = RealSIE(client=ExplodingClient(), cache_path=tmp_path / "c.sqlite")
    assert sie.rerank("q", ["", " "]) == [(0, 0.0), (1, 0.0)]
    assert sie.calls == 0


def test_realsie_skips_malformed_sie_rows(tmp_path):
    class Malformed(StubClient):
        def extract(self, model, item, labels):
            if "gliclass" in model:
                return {"classifications": [{"score": 0.9}, {"label": labels[4], "score": 0.4}]}
            return {"entities": [{"label": "exception type", "text": None},
                                 {"text": "orphan"},
                                 {"label": "exception type", "text": "OSError", "score": 0.9}]}

    sie = RealSIE(client=Malformed(), cache_path=tmp_path / "c.sqlite")
    assert sie.extract_facts("OSError") == {"exception type": ["OSError"]}
    assert [(c.cause, c.score) for c in sie.classify_cause("x")] == [("network", 0.4)]


def test_fake_embed_and_rerank_treat_none_as_empty():
    m = FakeSIE().embed([None, "timeout"])
    assert np.allclose(m[0], 0) and np.isclose(np.linalg.norm(m[1]), 1)
    assert FakeSIE().rerank(None, ["a", None]) == [(0, 0.0), (1, 0.0)]


def test_realsie_unreadable_cache_names_the_file(tmp_path):
    import sqlite3
    bad = tmp_path / "sie.sqlite"
    bad.write_text("not a database")
    with pytest.raises(sqlite3.DatabaseError, match=r"sie\.sqlite is unreadable.*Delete it"):
        RealSIE(client=ExplodingClient(), cache_path=bad)


@pytest.mark.live
def test_live_real_sie_shapes():
    s = Settings.from_env()
    if not s.has_sie:
        pytest.skip("no SIE configured")
    sie = RealSIE(base_url=s.sie_base_url, api_key=s.sie_api_key, cache_path=None)
    log = (FIX / "address_in_use.log").read_text()
    facts = sie.extract_facts(log)
    assert isinstance(facts, dict)
    ranked = sie.classify_cause(log)
    assert ranked and ranked[0].cause in CAUSE_LABELS
    m = sie.embed(["a", "b"])
    assert m.shape[0] == 2 and np.allclose(np.linalg.norm(m, axis=1), 1, atol=1e-3)
    assert len(sie.rerank("port", ["port in use", "typo"])) == 2
