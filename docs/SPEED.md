# Speed: stop early, run in parallel

Heisenhound proves things by running a test many times (20–30 per step). Two options make that faster without
changing what gets accepted.

## What changed

- **Stop early (on by default, `--no-early-stop` to turn off).** A batch ends as soon as its verdict cannot change:
  - a fix must pass every run, so the **first failure** rejects it;
  - a reproducer must fail at least 90% of runs, so once too many runs passed (3 of 20, 4 of 30) it is rejected.
  - Accepting still needs **every planned run**, so the proof is as strong as before. Only rejections get faster.
- **Parallel runs (`--workers N`, default 1).** Python uses pytest-xdist (`-n N`, install it in the target venv);
  JavaScript and Java start N test processes at a time. With early stopping, no new run starts once the verdict is
  decided.

Code: `runner.StopRule`, `runner.run_repeated` / `PytestRunner(workers=…)`, `langs.RepeatRunner(workers=…)`,
`FlakeAgent(early_stop=…)`. Reports record `planned`, `stopped_early` and `workers` per batch.
Tests: `tests/test_speed.py` (the stop rule never ends a batch that could still be accepted; same verdict with and
without early stopping; parallel is faster).

## Results

`python scripts/bench_speed.py` replays the same answers (reproducer, a fix that does not work, the real fix) through
the full agent in three modes, so only the run strategy changes. No LLM calls, $0. One Windows laptop, 12 logical CPUs,
one run per mode. Full tables: [bench/results/speed/SUMMARY.md](../bench/results/speed/SUMMARY.md).

| case | runs per step | one at a time | stop early | stop early + 4 parallel | same verdict | wrong fix: runs used |
|---|---|---|---|---|---|---|
| **real dask `test_failed_worker`** (wrong fix = the prompt-only agent's real fix) | 20 | 152 s | 121 s (1.3×) | **55 s (2.8×)** | yes | 20 → 1 |
| **real Java commons-collections `EmptyPropertiesTest`** (wrong fix = hand-written `flush()`) | 20 | 415 s | 415 s (1.0×, see note) | **260 s (1.6×)** | yes | 20 → 1 |
| toy JavaScript (node:test) | 10 | 43 s | 31 s (1.4×) | **11 s (3.9×)** | yes | 10 → 1 |
| toy Java (JUnit 5) | 10 | 85 s | 73 s (1.2×) | **36 s (2.4×)** | yes | 10 → 1 |
| toy Python (pytest) | 10 | 20 s | 18 s (1.1×) | 21 s (1.0×) | yes | 10 → 1 |

- Early stopping saves the time of every rejected attempt: the wrong dask fix took 4 s instead of 32 s.
- On the Java case, early stopping cut the wrong fix from 103 s to 38 s (most of that is the one `mvn test-compile`),
  but the total stayed at 415 s: in that mode the confirm and reproducer runs were slower (82 s vs 43 s, 106 s vs
  73 s) because our own test suite was running on the laptop at the same time. Per-stage numbers are in the summary.
  Java gains less from parallel runs because each batch starts with one serial compile.
- Parallel runs give most of the speed-up, but only when one run is slow. The toy Python test runs in milliseconds,
  so starting 4 xdist workers costs as much as it saves.

## Caveats

- **Parallel load changes timing, and these tests flake because of timing.** The dask test failed 3/20 as-is one at a
  time and 2/20 in parallel (normal noise at this size, but the effect is real in principle). Parallel is opt-in; for
  the final word, keep the accepting runs serial or re-check them serially.
- Tests that share ports or files can collide when run in parallel.
- One run per mode, one machine, other load not controlled. Not done yet: adaptive run counts
  (more runs for "fix alone", where 0 failures in N only bounds the failure rate at about 3/N).
