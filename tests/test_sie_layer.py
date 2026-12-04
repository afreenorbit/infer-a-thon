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
