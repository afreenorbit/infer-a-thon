"""Is the failure we reproduced locally the *same* failure CI saw?

The shakedown-flaky-test skill in dask/distributed leaves this judgement to a human. We
automate it: different exception types are never the same bug; otherwise compare SIE
embeddings of the line-number-free `Failure.signature_text()`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from .config import REPRO_TAG
from .logparse import Failure
from .sie_layer import SIEService

DEFAULT_THRESHOLD = 0.75
# At least this share of the local failures must match CI's. A reproducer that fails 20/20 but, say, half the
# time on a different bound is not "CI's failure every time". Chosen between the one mixed attempt on record
# (1 of 2 sampled failures match) and the lowest right-bug attempt (2 of 3): thin evidence, see the audit.
MIN_MATCH_FRACTION = 0.6


@dataclass
class Match:
    same: bool
    score: float
    reason: str
    local: Failure | None = None
    fraction: float = 1.0  # share of the local failures that match CI's

    def to_dict(self) -> dict:
        return {"same": self.same, "score": round(self.score, 3), "reason": self.reason,
                "fraction": round(self.fraction, 3),
                "local_signature": self.local.signature_text() if self.local else None}


_UNITS = {"b": 1, "kib": 2**10, "mib": 2**20, "gib": 2**30, "kb": 1e3, "mb": 1e6, "gb": 1e9,
          "": 1, "s": 1, "ms": 1e-3}
_NUM = r"(-?\d+(?:\.\d+)?)\s*([KMG]i?B|B|ms|s)?"
_RANGE_RE = re.compile(rf"Expected\s+{_NUM}\s*<=\s*([\w.]+)\s*<=\s*{_NUM}", re.I)
_CMP_RE = re.compile(r"^(?:AssertionError: )?assert (-?\d+(?:\.\d+)?) (==|<=|>=|<|>) (-?\d+(?:\.\d+)?)$")


def _qty(num: str, unit: str | None) -> float:
    return float(num) * _UNITS.get((unit or "").lower(), 1)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def off_side(f: Failure) -> str:
    """'above' / 'below' when the failure says a measured value missed an expected value or range,
    else ''. Handles pytest's `assert 9 == 10` and range messages like
    `Expected 150 MiB <= unmanaged_recent <= 170 MiB; got: ... unmanaged (recent): 171.70 MiB`."""
    lines = f.error_lines or []
    for i, e in enumerate(lines):
        m = _RANGE_RE.search(e)
        if m:
            lo, name, hi = _qty(m.group(1), m.group(2)), _norm(m.group(3)), _qty(m.group(4), m.group(5))
            for later in lines[i + 1:]:
                k, _, v = later.partition(":")
                vm = re.match(rf"\s*{_NUM}\s*$", v)
                if v and vm and _norm(k) == name:
                    val = _qty(vm.group(1), vm.group(2))
                    return "below" if val < lo else "above" if val > hi else ""
            return ""
        m = _CMP_RE.match(e.strip())
        if m and m.group(2) == "==":
            a, b = float(m.group(1)), float(m.group(3))
            return "below" if a < b else "above" if a > b else ""
    return ""


def range_name(f: Failure) -> str:
    """The quantity named in a range message, e.g. `unmanaged_recent` in
    `Expected 150 MiB <= unmanaged_recent <= 170 MiB`; else ''."""
    for e in f.error_lines or []:
        m = _RANGE_RE.search(e)
        if m:
            return _norm(m.group(3))
    return ""


def compare(ci: Failure, local: Failure, sie: SIEService, threshold: float = DEFAULT_THRESHOLD) -> Match:
    if ci.exception and local.exception and ci.exception != local.exception:
        return Match(False, 0.0, f"different exception: CI {ci.exception} vs local {local.exception}", local)
    if ci.test_name and local.test_name and ci.test_name != local.test_name:
        return Match(False, 0.0, f"different test: CI {ci.test_name} vs local {local.test_name}", local)
    # A failure raised by the reproducer's own code never reproduces CI (e.g. a copied assert).
    if "heisenhound-repro" in local.failing_line or any("heisenhound-repro" in e for e in local.error_lines[:2]):
        return Match(False, 0.0, "the failure was raised by the reproducer's own code, not the test", local)
    # Same message text can come from a different assert (e.g. `assert 2 == 1` on two different
    # lines): if both sides know the failing source line, they must agree.
    if ci.failing_line and local.failing_line and ci.failing_line != local.failing_line:
        return Match(False, 0.0, f"different failing line: CI `{ci.failing_line[:80]}` vs local "
                                 f"`{local.failing_line[:80]}`", local)
    # The same range message about a different quantity (`spilled` vs `unmanaged_recent`) is a different failure.
    ci_q, local_q = range_name(ci), range_name(local)
    if ci_q and local_q and ci_q != local_q:
        return Match(False, 0.0, f"different quantity out of range: CI {ci_q} vs local {local_q}", local)
    # Same message, value off on the other side (dask/distributed#9404: CI read 171.7 MiB > 170 MiB
    # cap - noise; a reproducer read 0 B < 150 MiB - a different, timing bug).
    ci_side, local_side = off_side(ci), off_side(local)
    if ci_side and local_side and ci_side != local_side:
        return Match(False, 0.0, f"value is off on the other side: CI {ci_side} vs local {local_side}", local)
    vecs = sie.embed([ci.signature_text(), local.signature_text()])
    score = float(vecs[0] @ vecs[1])
    same = score >= threshold
    verdict = "matches" if same else "below threshold"
    return Match(same, score, f"signature similarity {score:.2f} {verdict} ({threshold:.2f})", local)


def best_match(ci: Failure, local_failures: Sequence[Failure], sie: SIEService,
               threshold: float = DEFAULT_THRESHOLD, min_fraction: float = MIN_MATCH_FRACTION) -> Match:
    if not local_failures:
        return Match(False, 0.0, "no local failures to compare")
    matches = [compare(ci, lf, sie, threshold) for lf in local_failures]
    best = max(matches, key=lambda m: (m.same, m.score))
    fraction = sum(m.same for m in matches) / len(matches)
    best.fraction = fraction
    if best.same and fraction < min_fraction:
        other = next(m for m in matches if not m.same)
        return Match(False, best.score,
                     f"only {sum(m.same for m in matches)}/{len(matches)} local failures match CI "
                     f"(need >= {min_fraction:.0%}); the others: {other.reason}", best.local, fraction)
    return best
