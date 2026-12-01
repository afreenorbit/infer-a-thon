"""Is the failure we reproduced locally the *same* failure CI saw?

The shakedown-flaky-test skill in dask/distributed leaves this judgement to a human. We
automate it: different exception types are never the same bug; otherwise compare SIE
embeddings of the line-number-free `Failure.signature_text()`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .config import REPRO_TAG
from .logparse import Failure
from .sie_layer import SIEService

DEFAULT_THRESHOLD = 0.75


@dataclass
class Match:
    same: bool
    score: float
    reason: str
    local: Failure | None = None

    def to_dict(self) -> dict:
        return {"same": self.same, "score": round(self.score, 3), "reason": self.reason,
                "local_signature": self.local.signature_text() if self.local else None}


def compare(ci: Failure, local: Failure, sie: SIEService, threshold: float = DEFAULT_THRESHOLD) -> Match:
    if ci.exception and local.exception and ci.exception != local.exception:
        return Match(False, 0.0, f"different exception: CI {ci.exception} vs local {local.exception}", local)
    if ci.test_name and local.test_name and ci.test_name != local.test_name:
        return Match(False, 0.0, f"different test: CI {ci.test_name} vs local {local.test_name}", local)
    # A failure raised by the reproducer's own code never reproduces CI (e.g. a copied assert).
    if REPRO_TAG in local.failing_line or any(REPRO_TAG in e for e in local.error_lines[:2]):
        return Match(False, 0.0, "the failure was raised by the reproducer's own code, not the test", local)
    # Same message text can come from a different assert (e.g. `assert 2 == 1` on two different
    # lines): if both sides know the failing source line, they must agree.
    if ci.failing_line and local.failing_line and ci.failing_line != local.failing_line:
        return Match(False, 0.0, f"different failing line: CI `{ci.failing_line[:80]}` vs local "
                                 f"`{local.failing_line[:80]}`", local)
    vecs = sie.embed([ci.signature_text(), local.signature_text()])
    score = float(vecs[0] @ vecs[1])
    same = score >= threshold
    verdict = "matches" if same else "below threshold"
    return Match(same, score, f"signature similarity {score:.2f} {verdict} ({threshold:.2f})", local)


def best_match(ci: Failure, local_failures: Sequence[Failure], sie: SIEService,
               threshold: float = DEFAULT_THRESHOLD) -> Match:
    if not local_failures:
        return Match(False, 0.0, "no local failures to compare")
    matches = [compare(ci, lf, sie, threshold) for lf in local_failures]
    return max(matches, key=lambda m: (m.same, m.score))
