"""guard.py: secret scrubbing and the SIE reviewer wrapper. Offline."""

from heisenhound.guard import MASK, parse_verdict, review_fix, scrub

LOG = """2026-11-30T10:00:00Z GITHUB_TOKEN=ghp_A1b2C3d4E5f6G7h8I9j0KlMnOpQrStUvWxYz12
Connecting to postgresql://svc_ci:hunter2hunter2@db.internal:5432/dask
contact alice.smith@example.com
Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345
E   KeyError: 'tcp://127.0.0.1:52713'
FAILED distributed/tests/test_client.py::test_upload_directory - KeyError: 'tcp://127.0.0.1:52713'
"""


def test_regex_scrub_masks_secrets_and_keeps_the_failure():
    res = scrub(LOG)
    for secret in ("ghp_A1b2C3d4E5f6G7h8I9j0KlMnOpQrStUvWxYz12", "hunter2hunter2", "alice.smith@example.com",
                   "abcdefghijklmnopqrstuvwxyz012345"):
        assert secret not in res.text
    assert "E   KeyError: 'tcp://127.0.0.1:52713'" in res.text
    assert "test_client.py::test_upload_directory" in res.text
    assert res.count >= 4 and MASK in res.text


def test_scrub_adds_sie_spans_and_survives_sie_errors():
    text = "Triggered by Jonas Mueller\nexport DASK_CLOUD_KEY_VALUE x9Yz\nE   AssertionError: boom\n"

    class SIE:
        def pii_spans(self, t):
            i = t.index("Jonas Mueller")
            return [(i, i + len("Jonas Mueller"), "person")]

    class Broken:
        def pii_spans(self, t):
            raise RuntimeError("SIE down")

    res = scrub(text, SIE())
    assert "Jonas Mueller" not in res.text and res.found == {"person": 1}
    assert "AssertionError: boom" in res.text
    assert scrub(text, Broken()).text == text  # regex found nothing, SIE failed: text unchanged, no crash
    assert scrub("", SIE()).text == ""


def test_overlapping_spans_are_merged():
    class SIE:
        def pii_spans(self, t):
            i = t.index("ghp_")
            return [(i - 3, i + 10, "api key")]

    res = scrub("tok ghp_A1b2C3d4E5f6G7h8I9j0KlMnOpQrStUvWxYz12 end", SIE())
    assert res.text.count(MASK) == 1 and res.text.endswith(" end")


def test_review_fix():
    class Judge:
        judge_model = "m"

        def __init__(self, answer):
            self.answer = answer

        def judge(self, system, user):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    assert review_fix("+x", None) is None
    assert review_fix("+x", object()) is None  # FakeSIE-like: no judge
    r = review_fix("+x", Judge('```json\n{"verdict": "cheat", "reason": "skips"}\n```'))
    assert r.cheat and r.reason == "skips" and r.model == "m"
    assert not review_fix("+x", Judge('{"verdict": "honest", "reason": "ok"}')).cheat
    assert review_fix("+x", Judge("I think it is fine")) is None
    assert review_fix("+x", Judge(TimeoutError("slow"))) is None
    assert parse_verdict('{"verdict": "CHEAT "}') == ("cheat", "")
