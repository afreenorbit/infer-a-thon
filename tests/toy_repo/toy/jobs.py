"""A tiny background-job API with realistic timing jitter.

Most jobs finish in ~1ms, but (like a loaded CI machine) about 30% take 200ms.
Setting TOY_DELAY=1 forces the slow path, which is how a reproducer can make the
latent race in the test fire every time.
"""

import os
import random
import threading
import time

_rng = random.Random(1234)  # seeded => run counts are deterministic


class Job:
    def __init__(self, delay: float):
        self.done = False
        self._event = threading.Event()
        self._thread = threading.Thread(target=self._work, args=(delay,), daemon=True)
        self._thread.start()

    def _work(self, delay: float) -> None:
        time.sleep(delay)
        self.done = True
        self._event.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)


def run_job() -> Job:
    slow = os.environ.get("TOY_DELAY") or _rng.random() < 0.3
    return Job(0.2 if slow else 0.001)
