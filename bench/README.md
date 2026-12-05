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
- `logparse.normalize_nodeid` collapses pytest-repeat suffixes (`test_x[3-30]` -> `test_x`). A real
  parametrize id made of two integers (`test_x[1-2]`) has the same shape and collapses too; one nodeid
  can't tell them apart, so this is accepted rather than guessed. No case in `cases.yaml` is parametrized.

## Running the benchmark safely

- `heisenhound bench` refuses to replace existing `<mode>.json` / `SUMMARY.md` in the output dir
  (default `bench/results`) unless `--overwrite` is passed; use `--out <dir>` for scratch runs. Only the
  sections it computed are written; other `*.json` files are left as they are and are added to
  `SUMMARY.md` if they are readable (a corrupt one is skipped with a warning).
- An unknown `--mode` or an `--only` id that matches no case is an error (ids are whitespace-stripped).
- If `TARGET_REPO` is missing, or no case's pre-fix test source resolves in it, the log+test source rows
  (kNN, fusion, LLM) are skipped with a warning instead of silently running on log text only. Partial
  coverage is reported as a warning.
- `load_cases` rejects duplicate ids (kNN leave-one-out and `--only` are keyed by id), empty ids,
  non-mapping rows and rows missing `id`/`nodeid`/`cause`; ids are read as strings.

## Triage classifier changes (after `triage.json` was generated)

`bench/results/triage.json` was produced before these changes and has not been regenerated.

- **Case-ID leave-one-out.** `eval_triage` and `fused_classifier` pass `Case` objects; text-only
  classifiers are wrapped with `on_text(fn, text_of=Case.query_text)`. `knn_classifier` excludes the
  query by `case.id` (it used `keys.index(text)`, so of two cases with identical text, e.g.
  `dont_steal_long_running_tasks` / `remove_replicas_while_computing`, one voted for itself), and
  `llm_context_classifier` looks up context by `case.id`. kNN uses a stable sort, so equal similarities
  keep case order, and with no labelled cases it returns the default label order without SIE calls.
- **`Case.clue_text()`** = `query_text()` + the case's nodeid when the parsed failure has none (23/26
  logs are pasted fragments) + a `CLUES:` block of `>` source lines, Python-style frames with their code
  line, and chained exception lines (`logparse.traceback_clues`). The keyword baseline and the keyword
  half of fusion read `clue_text()`. `query_text()` is unchanged, so SIE cache keys stay valid.
- **Keyword matcher K1** (`FakeSIE.classify_cause`, also the agent's offline classifier): whole-token
  matching, so `slow` no longer fires on `slowinc`, `task`/`state` on `TaskState`, `wait` on `waiting`,
  `port` on `import`; a trailing `*` marks a stem (`interleav*`, `pollut*`, `nondetermin*`, `leak*`);
  each keyword counts at most once per text. The keyword lists themselves are unchanged (no tuning on
  the 26 cases).
- **Keyword baseline returns `[]` when no keyword matches** (`bench.keyword_classifier`), so "no signal"
  counts as a miss instead of the label-order default (`timing` first). `FakeSIE.classify_cause` still
  returns every label.
- **Fusion.** Each classifier adds `w / (rank + 2)` per label and counts a label at most once. Mirrored
  rankings tie exactly (6/26 top-1 ties on this set), so ties are broken explicitly by the first
  classifier's rank (kNN in the fusion row); with the order reversed, fusion top-1 would be 7/26 instead
  of 12/26. A `weights` tuple whose length differs from the number of classifiers raises `ValueError`
  (it used to drop classifiers silently).
- **Input guards.** `logparse.clean_lines(None)` returns `[]` (covers `parse_log`, `traceback_clues`,
  `tail`, `summarize_counts`). `RealSIE` makes no SIE call for blank text: `classify_cause` returns `[]`,
  `extract_facts` returns `{}`, `rerank` returns score 0.0 for every doc, `embed` gives blank items a zero
  row (and raises `ValueError` if all are blank). `embed` raises `ValueError` naming both counts if SIE
  returns the wrong number of vectors; a classification without a score counts as 0.0.
  `FakeSIE.extract_facts(None)` treats `None` as `""`. `Case.failure_text()` ignores directories, and
  `load_cases` raises `ValueError` naming the bad row (top-level mapping, non-mapping row, missing
  `id`/`nodeid`/`cause`).
- **More guards.** `clean_lines` strips a leading BOM; section titles only turn `.` into `::` before
  the `[params]` (so `test_x[0.5]` keeps its traceback); blank logs don't count as labelled cases;
  `knn_classifier` rejects `k < 1`; `fused_classifier` treats a `None` output as no ranking; `RealSIE`
  doesn't send blank rerank docs (they score 0.0), skips malformed SIE rows (no label, entity text
  `None`), and reports an unreadable cache file with its path and a hint to delete it;
  `FakeSIE.embed`/`rerank` treat `None` as `""`.

Offline numbers with these changes (26 cases, SIE cache only, 0 SIE calls):

| classifier | top-1 | top-3 | vs `triage.json` | how measured |
|---|---|---|---|---|
| SIE zero-shot | 0/26 (0.0%) | 8/26 (30.8%) | same | exact (cached scores) |
| SIE kNN log-only | 9/26 (34.6%) | 18/26 (69.2%) | same | exact (cached bge-m3 vectors) |
| keyword baseline (K1 + `clue_text`, `[]` on no match) | 5/26 (19.2%) | 9/26 (34.6%) | top-1 −2, top-3 −7 cases | exact (offline) |
| kNN log+source + keywords (fusion) | ~12/26 (46.2%) | ~19/26 (73.1%) | top-3 +1 case | estimate, see below |
| SIE kNN log+source | not re-measured | not re-measured | — | needs live SIE |

- The keyword baseline fell from 7/26 and 16/26 because its old hits came from substring matches
  (`slowinc`, `TaskState`) and from the `timing`-first default: 11 of 26 `clue_text`s match no keyword.
  Returning `[]` for those also stops them pushing `timing` up inside fusion, which gains one top-3 hit.
- The local cache has no embeddings for `context_text`, so kNN log+source cannot be recomputed offline.
  The fusion estimate combines the kNN log+source top-3 rows stored in `triage.json` with the current
  keyword ranking; the same method reproduces the stored fusion result (12/26, 18/26) exactly. The case-ID
  fix can change only `remove_replicas_while_computing` in kNN log+source (currently correct), so after a
  live re-run expect kNN log+source top-1 9–10/26 and top-3 19–20/26, and fusion top-1 11–12/26 and
  top-3 18–19/26.

## Ranking knobs tried offline (kNN `power`, fusion weights)

Measured on the 26 cases with cached bge-m3 vectors of `query_text()` (kNN log-only view), 0 SIE calls.
The cache has no log+test source embeddings, so those rows were not re-measured.

- **`knn_classifier(..., power=p)`**: each neighbour votes `max(sim, 0) ** p`. With k=5: p=1 gives 9/26
  top-1 and 18/26 top-3; p≥16 gives 10/26 and 19/26 (flat up to p=128). Nested leave-one-out, choosing p
  on 25 cases and testing on the held-out one, picked p=16 every time and gave the same 10/26 and 19/26.
  That is one case each, so **the default stays `power=1`**; flip it after a live re-run confirms the
  log+test source view. For reference, 1-NN gives 11/26 top-1 but only 17/26 top-3.
- **k**: changing k (3, 7, 9, all) at p=1 did not help; nested leave-one-out over k gave 5/26 top-1.
- **Fusion weight for kNN vs keywords** (w in 0.5–3): no setting beat the default in nested
  leave-one-out (8/26 and 18/26 vs 9/26 and 18/26 with w=1), so weights stay equal.
