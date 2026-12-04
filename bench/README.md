# Benchmark dataset

`cases.yaml` — **59 flaky-test fixes from dask/distributed (2022–2026)**, one per fixed test.

| field | meaning |
|---|---|
| `id`, `nodeid` | the flaky test |
| `pr`, `fix_sha`, `parent_sha` | the upstream fix and the commit just before it (bug present) |
| `cause` | **hand label**, assigned by reading the *fix diff / commit message* (never the failure log) — see `scripts/build_cases.py` |
| `failure_log` | real failure text: traceback blocks from the PR / linked issue (`logs/<id>.log`), or a local run of the pre-fix test (`logs/<id>.local.log`) |
| `failure_source` | URL / origin of that text |
| `reproducible_here` | did the pre-fix test fail sometimes (but not always) on the dev machine (`scripts/scout_repro.py`) |

## How it was built (reproducible)

```bash
python scripts/mine_cases.py ../distributed --since 2022-01-01 > bench/cases.draft.yaml   # 59 drafts
python scripts/fetch_failures.py bench/cases.draft.yaml        # tracebacks from GitHub (cached in bench/raw/)
python scripts/scout_repro.py bench/cases.draft.yaml --ids ... --count 30   # local flakiness
python scripts/build_cases.py                                  # merge hand labels -> cases.yaml
```

Only **code blocks that look like test failures** are kept from PRs/issues — the human prose that explains
the cause is dropped so the classifier cannot read the answer.

Label distribution: timing 22 · environment 14 · concurrency 11 · nondeterminism 6 · network 5 ·
resource_leak 1 · test_order 0.

## Known limitations

- Cases before ~2025 need a dask version matching their era: the pre-fix code does not import against the
  2026 `dask` in our venv. End-to-end (10d) runs therefore use 2025–2026 cases; triage (10b) and retrieval
  (10c) use all cases with a failure log.
- `replay/<case>/ci.log` files marked `# reconstructed` were rebuilt from a forced local failure because the
  upstream PR had no traceback; they say so in their first line.
- The `keyword baseline` (`FakeSIE.classify_cause`) matches keywords as plain substrings, so `slow` fires on the test helper `slowinc` and `task`/`state` fire on `TaskState` reprs. The fusion row (kNN log+source + keywords) uses that same matcher and is left unchanged, so its numbers keep this behavior. With n=26 labelled cases, each case is ~3.8 percentage points, so small keyword changes move top-1 by whole cases.
