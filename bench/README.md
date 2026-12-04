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
- With n=26 labelled cases, each case is ~3.8 percentage points, so small changes move top-1 by whole cases.

## Triage classifier changes (after `triage.json` was generated)

`bench/results/triage.json` was produced before these changes and has not been regenerated.

- **Case-ID leave-one-out.** `eval_triage` and `fused_classifier` now pass `Case` objects; text-only
  classifiers are wrapped with `on_text(fn, text_of=Case.query_text)`. `knn_classifier` excludes the
  query by `case.id` (it used `keys.index(text)`, so of two cases with identical text, e.g.
  `dont_steal_long_running_tasks` / `remove_replicas_while_computing`, one voted for itself), and
  `llm_context_classifier` looks up context by `case.id`.
- **`Case.clue_text()`** = `query_text()` + the case's nodeid when the parsed failure has none (23/26
  logs are pasted fragments) + a `CLUES:` block of `>` source lines, Python-style frames with their code
  line, and chained exception lines (`logparse.traceback_clues`). The keyword baseline and the keyword
  half of fusion read `clue_text()`. `query_text()` is unchanged, so SIE cache keys stay valid.
- **Keyword matcher K1** (`FakeSIE.classify_cause`, also the agent's offline classifier): whole-token
  matching, so `slow` no longer fires on `slowinc`, `task`/`state` on `TaskState`, `wait` on `waiting`,
  `port` on `import`; a trailing `*` marks a stem (`interleav*`, `pollut*`, `nondetermin*`, `leak*`);
  each keyword counts at most once per text. The keyword lists themselves are unchanged (no tuning on
  the 26 cases).

Offline numbers with these changes (26 cases, SIE cache only, 0 SIE calls):

| classifier | top-1 | top-3 | vs `triage.json` | how measured |
|---|---|---|---|---|
| SIE zero-shot | 0/26 (0.0%) | 8/26 (30.8%) | same | exact (cached scores) |
| SIE kNN log-only | 9/26 (34.6%) | 18/26 (69.2%) | same | exact (cached bge-m3 vectors) |
| keyword baseline (K1 + `clue_text`) | 7/26 (26.9%) | 14/26 (53.8%) | top-3 −2 cases | exact (offline) |
| kNN log+source + keywords (fusion) | ~12/26 (46.2%) | ~18/26 (69.2%) | same | estimate, see below |
| SIE kNN log+source | not re-measured | not re-measured | — | needs live SIE |

- The keyword baseline's top-1 stays at 7/26 because K1 removes false positives without adding signal:
  11 of 26 `clue_text`s match no keyword and fall back to label order (`timing` first). The lost top-3
  hits came from substring matches.
- The local cache has no embeddings for `context_text`, so kNN log+source cannot be recomputed offline.
  The fusion estimate combines the kNN log+source top-3 rows stored in `triage.json` with the new keyword
  ranking; the same method reproduces the stored fusion result (12/26, 18/26) exactly. The case-ID fix
  can change only `remove_replicas_while_computing` in kNN log+source (currently correct), so after a
  live re-run expect kNN log+source top-1 9–10/26, top-3 19–20/26, and fusion top-1 11–12/26.
