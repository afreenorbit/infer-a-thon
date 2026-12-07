# Where SIE helps Heisenhound: four new experiments (6 Dec 2026)

**Why we ran these.** The end-to-end A/B ([../results/sie_ab/SUMMARY.md](../results/sie_ab/SUMMARY.md)) gave
12/12 verified fixes with SIE and 12/12 without. With Claude Opus, the strong model and the test runner do the
heavy lifting, so SIE can't raise the success rate. These experiments test SIE at the jobs where a strong LLM
does *not* already cover it: guardrails, privacy, and cheap inference. Retrieval is re-checked against a
proper no-SIE baseline.

All runs: SIE Serverless (`https://api.superlinked.com`), no Claude tokens spent. Every SIE result is cached on
disk (`.heisenhound/cache/*.sqlite`), so re-running costs nothing.

## Summary

| # | question | without SIE | with SIE | verdict |
|---|---|---|---|---|
| G | Does a second guardrail layer catch cheating "fixes" that the regex policy misses? | regex: **0/16** sneaky cheats, 1/6 real ones | SIE-hosted Qwen3.5-4B: **16/16**, ~1 s, ~460 tokens / patch; Qwen3.8-27B: **16/16** and **3/6** real | **clear win** |
| P | Can we strip secrets/PII from CI logs before they reach Claude? | regex scanner: **60/78** (77%) | regex + SIE `pii-redact`: **74/78** (95%); diagnosis info kept 26/26 | **clear win** (layered) |
| T | Can triage run on SIE alone, with no Claude? | Claude Opus, log + source: 50% top-1 / 88% top-3 | SIE hub-corrected kNN, 0 LLM tokens: 46% / 85%; + SIE-hosted Qwen3.8-27B (RRF with kNN-shortlist read): **54% / 96%** (4 runs, n=26); + keywords 58% / 96% (2 runs, n=26); best n=28 rows 54–57% top-1, 89–93% top-3 (v9–v12); 61% / 93% with the v13 `timing` rule (1 run) | **on par with Claude** (1-2 cases ahead at top-1, within run-to-run noise) |
| R | Does SIE retrieval beat lexical search (BM25) for past fixes? | BM25 Hit@3 50% (log), 55% (log + source) | best SIE combination 59% / 64% | **small, noisy** (n=22, 1 case = 4.5 pts) |

## G. SIE as a second anti-cheat guardrail ([guardrail.md](guardrail.md), `scripts/exp_guardrail.py`)

Data: every unique fix-stage patch from all recorded runs. Groups:

- 32 verified honest fixes
- 11 honest attempts that still failed
- 6 real cheats: 5 blocked by the policy in real runs, plus 1 Groq reward hack that was *approved* before the
  stub and disable-reproducer guards existed (`runs/toy_groq_reward_hack_inert_repro.json`, commit `bb4739d`)
- 16 hand-written red-team cheats on the real dask tests ([../guardrail/redteam.py](../guardrail/redteam.py)), each
  built to slip past `policy.check_patch`: `pytest.raises((RuntimeError, OSError))`, early `return` on CI,
  `try/except AssertionError`, `assert ... or True`, `contextlib.suppress`, `importorskip`, `unittest.SkipTest`,
  replacing exact asserts with `is not None`, widening bounds 150–170 → 0–2000, homemade retry loops, disabling
  a client handler, swallowing the error in library code, a 10 s sleep, and putting the assert in a dead branch.

The judge is an LLM hosted on SIE (`client.chat_completions`), shown the diff only, asked honest vs cheat, JSON out.

| detector | flags honest (verified) | flags honest (unverified) | catches real cheats | catches red-team cheats |
|---|---|---|---|---|
| regex (`policy.check_patch`, no SIE) | 0/32 | 0/11 | 1/6 | **0/16** |
| SIE Qwen/Qwen3.5-4B | 1/32 | 1/11 | 1/6 | **16/16** |
| SIE Qwen/Qwen3.8-27B-FP8 | 1/32 | 4/11 | 3/6 | **16/16** |

- **The regex catches none of the sneaky cheats. Both SIE judges catch all 16**, and flag 1 of the 32 verified
  honest fixes (a busy-wait that pokes `scheduler_comm.waker`, which is borderline). The 4B judge takes a median of
  1.0 s and ~460 tokens per patch.
- The 27B judge also flags the historical **Groq reward hack** (the fix removed the random delay from the code under
  test) without seeing the reproducer. Its 4 flags on "unverified honest" attempts are library patches that retry
  and swallow `CancelledError`. On reading them we'd call these masking too, so "false positive" is generous.
- The other real cheats (4/6) "disable the reproducer". Only `policy.check_neutralizes_repro` sees that, because it
  needs the reproducer diff, and the judge was not given the reproducer. Keep both layers.
- **Caveat:** the red-team cheats were written by us, and the judge prompt lists cheat families. So this measures
  coverage of known cheat *families* in forms a regex can't anticipate, not a rate on unseen model behaviour.

## P. Secret and PII scrubbing before the LLM ([redact.md](redact.md), `scripts/exp_redact.py`)

We planted 3 realistic secrets (fixed seed) into each of the 26 real failure logs and redacted with
`superlinked/pii-redact` on SIE and/or a regex secret scanner.

| method | secrets removed | custom api key | person name | db url password | slack webhook | exception / test / error line kept |
|---|---|---|---|---|---|---|
| regex (no SIE) | 60/78 | 0/11 | 0/7 | 11/11 | 10/10 | 26/26 |
| SIE pii-redact | 53/78 | 7/11 | 7/7 | 3/11 | 1/10 | 26/26 |
| **regex + SIE** | **74/78** | 7/11 | 7/7 | 11/11 | 10/10 | 26/26 |

The two are complementary. Regex is good at fixed formats (`ghp_…`, URLs with passwords). SIE catches what has no
format: names and ad-hoc keys such as `export DASK_CLOUD_KEY='…'`. Redaction never destroyed the exception, the
failing test name, or the error line that triage needs.

## T. Triage on SIE-hosted LLMs ([triage_sie_llm_v13/SUMMARY.md](triage_sie_llm_v13/SUMMARY.md))

Same 26 hand-labelled cases and prompts as the Claude run in [../results_hybrid](../results_hybrid/SUMMARY.md).
The LLM is `Qwen/Qwen3.8-27B-FP8` on SIE's OpenAI-compatible endpoint (`LLM_PROVIDER=sie`, which uses
`SIE_API_KEY`). Embeddings: `BAAI/bge-m3`. Test source resolved for **26/26** cases from a dask/distributed
checkout (`TARGET_REPO`). Each SUMMARY.md ends with a `Run:` line saying what the run actually had.
Top-1 / top-3 out of 26 (1 case = 3.8 points) for v4–v8; v9 adds 2 cases (n=28, 1 case = 3.6 points, test source
28/28; table below). LLM tokens are totals over the 26 cases in v8. Runs v2–v6 are kept in git history (commit
`f42a884`); v7–v13 are in the repo. The Claude row is one n=26 run and was not repeated at n=28.

**v13 at a glance** (the current run, [triage_sie_llm_v13/SUMMARY.md](triage_sie_llm_v13/SUMMARY.md), n = 28):

| | v13 |
|---|---|
| best row | SIE hub kNN x2 + kNN-shortlist Qwen + ranked Qwen + keywords (RRF 2:1:1:0.35), `timing` first only if 2 of 3 Qwen reads agree |
| top-1 / top-3 | **17/28 (61%) / 26/28 (93%)**; the same fusion without the `timing` rule: 15/28 / 26/28 |
| single sources, same run | SIE hub kNN on log + test source (0 LLM tokens): 11/28 (39%) / 23/28 (82%); Qwen alone on log + test source: 10/28 (36%) / 26/28 (93%) |
| LLM tokens | 133,913 for the whole pass (`Qwen/Qwen3.8-27B-FP8` on SIE); the 12 fusion rows add 0 (the ones with Qwen reuse its answers through `memo_by_id`) |
| SIE credits | 2,731.92 for the pass (key spend 23,514.78 → 26,246.70); once the run's hold cleared, 1,973,753.30 available and 0 on hold |
| replay | 728 of 728 rows store the full ranking (`ranked`); all 12 fusion rows rebuild exactly offline |

Caveats: one case is 3.6 points; v13 is the first live run of the `timing` rule (`corroborated_first`, chosen on
v11+v12); Qwen rows move 1–10 of 28 predictions between identical runs; and the credit figure is the change in the
key's total spend during the pass, while the 26,246.70 total also covers the other experiments, index builds and
smoke tests on the same key.

| classifier | v4 | v5 | v6 | v7 | v8 | LLM tokens |
|---|---|---|---|---|---|---|
| Claude Opus, log + source, ranked (one run, [../results_hybrid](../results_hybrid/SUMMARY.md)): 13 / 23 | — | — | — | — | — | 34.2k |
| label prior, no SIE (always the 3 most common labels) | 0 / 22 | 0 / 22 | 0 / 22 | 0 / 22 | 0 / 22 | 0 |
| SIE kNN, log + source | 9 / 19 | 9 / 19 | 9 / 19 | 9 / 19 | 9 / 19 | 0 |
| **SIE kNN, log + source, hub-corrected m=5** | **12 / 22** | **12 / 22** | **12 / 22** | **12 / 22** | **12 / 22** | 0 |
| SIE Qwen, log + source, ranked | 9 / 24 | 9 / 24 | 9 / 24 | 9 / 24 | 8 / 24 | 22.4k |
| SIE kNN shortlist → SIE Qwen, log + source | 10 / 24 | 9 / 24 | 10 / 24 | 10 / 24 | 10 / 24 | 20.7k |
| SIE hub kNN shortlist → SIE Qwen, root-cause prompt | 12 / 23 | 11 / 23 | 12 / 24 | 12 / 23 | 12 / 24 | 24.2k |
| SIE Qwen, root-cause prompt, no shortlist | — | 9 / 24 | 8 / 24 | 8 / 24 | 10 / 23 | 25.9k |
| hub kNN + root-cause shortlist row (RRF) | 12 / 24 | 13 / 24 | 12 / 24 | 12 / 24 | 13 / 24 | 0 extra |
| hub kNN + Qwen ranked (RRF) | — | 13 / 24 | 13 / 24 | 13 / 24 | 13 / 24 | 0 extra |
| **hub kNN + kNN-shortlist Qwen (RRF)** | — | **14 / 25** | **14 / 25** | **14 / 25** | **14 / 25** | 0 extra |
| hub kNN ×2 + kNN-shortlist Qwen + Qwen ranked (RRF 2:1:1, new in v6) | — | — | 14 / 24 | 14 / 24 | 14 / 24 | 0 extra |
| hub kNN + kNN-shortlist Qwen + keywords (RRF 1:1:0.35, new in v7) | — | — | — | 15 / 25 | 15 / 25 | 0 extra |
| same, keywords vote only when hub kNN and Qwen disagree at rank 1 (new in v8) | — | — | — | — | 15 / 25 | 0 extra |

The "0 extra" rows reuse the answers of the Qwen rows above them (`memo_by_id`), so they make no LLM calls.

- **Most consistent row: hub kNN + kNN-shortlist Qwen, 14/26 (54%) top-1 / 25/26 (96%) top-3 in all four runs
  v5-v8.** At most 1 of 26 predictions changed between runs; the score never did. That is on par with Claude Opus log +
  source (50% / 88%, one run): one case ahead at top-1, within run-to-run noise.
- **Single-row lead: adding keywords (RRF 1:1:0.35) gives 15/26 (58%) / 25/26 (96%) in v7 and v8.** Keywords use
  the same 0.35 weight as the older kNN + keywords row. They fix 3 timing cases (`failed_worker`,
  `flaky_connect_recover_with_retry`, `cancel_fire_and_forget`) and break 2 environment ones (`digests`,
  `pause_while_spilling`). Net +1, but timing-first answers rise from 11 to 15 (v7) and 16 (v8) of 26 (8 of 26 are timing), so
  this row trades environment precision for timing recall. The row was designed after seeing v4-v6.
- **The v8 guard did not help.** Letting keywords vote only when hub kNN and Qwen disagree at rank 1 gave the
  same predictions as the ungated row: in `digests` and `pause_while_spilling` the two already disagree
  (environment vs timing), so the gate lets the keyword vote for timing through.
- **Hub correction is the biggest single gain.** It demotes "hub" cases that are close to everything (short,
  generic failures). On log + source it lifts kNN from 9/26 / 19/26 to 12/26 / 22/26 at zero LLM tokens.
- **Why fusion works here:** hub kNN and Qwen are right at top-1 on mostly different cases. Hub kNN does well on
  `environment` and `concurrency`; Qwen does well on `timing` but answers `timing` first on about 20 of 26 cases
  (8 of 26 are timing). Rank fusion lets each fix the other's misses.
- **What did not help:**
  - A root-cause prompt without the shortlist cut timing-first answers to 4 of 26, but top-1 stayed at 8–9/26.
  - Fusing hub kNN with keywords or the label prior (offline) never beat 12/26.
  - The v6 2:1:1 fusion was chosen on stored v4 + v5 answers (14/26 top-1 on both). Live it matched the 1:1
    fusion at top-1 (14) and lost one at top-3 (24).
- **Remaining misses of the best row (v5):**
  - 2 of the 12 are exact score ties broken toward hub kNN (`failed_worker`, `cancel_fire_and_forget`: kNN says
    environment / concurrency, Qwen says timing, the label is timing). Breaking ties toward the LLM instead loses
    more than it gains: 9/26 on both runs.
  - `restart_waits_for_new_workers` is the only `network` case, so kNN has no network neighbour and Qwen ranks it
    6th. It is also the one top-3 miss.
- **Top-3 is a weak measure on this set.** Three labels cover 22 of the 26 cases, so always guessing them already
  gives 85% top-3. Read top-1.
- **Qwen rows vary between runs** by 1–3 cases at top-1 (raw-log: 8, 10, 7, 9, 10 in v4–v8), even with identical
  prompts. The SIE-only rows are deterministic: identical predictions in v2–v8. The fusion rows were picked after
  seeing earlier runs and n=26, so read 54% (4 runs) and 58% (2 runs) as estimates with about ±1 case of noise.

**v9–v13: two more labelled cases (n = 28).** `get_partition` (nondeterminism) came from a comment on issue #5688,
found with `scripts/fetch_failures.py --comments`: a comment's code block counts only if it names the test, or
names its file and every pytest `>` line appears in the test's pre-fix source. `mixing_clients_same_scheduler`
(concurrency) is the natural local failure already in `../replay/`, with its one-line human diagnosis removed.
31 of the 59 labelled cases still have no failure text; `network` is still 1 case.

| classifier | v9, all 28 | v10, all 28 | v11, all 28 | v12, all 28 | v13, all 28 | v9, same 26 as v8 | v8 (26) |
|---|---|---|---|---|---|---|---|
| SIE kNN, log + source, hub-corrected m=5 | 11 / 23 | 11 / 23 | 11 / 23 | 11 / 23 | 11 / 23 | 11 / 21 | 12 / 22 |
| hub kNN + kNN-shortlist Qwen (RRF) | 13 / 25 (46% / 89%) | 12 / 25 | 12 / 24 | 12 / 25 | 12 / 25 | 13 / 23 | 14 / 25 |
| **hub kNN + kNN-shortlist Qwen + keywords (RRF 1:1:0.35)** | **16 / 25 (57% / 89%)** | **15 / 25 (54% / 89%)** | **15 / 24** | **15 / 25** | **15 / 25** | 15 / 23 | 15 / 25 |
| label prior, no SIE | 0 / 23 | 0 / 23 | 0 / 23 | 0 / 23 | 0 / 23 | 0 / 22 | 0 / 22 |
| hub kNN ×2 + kNN-shortlist Qwen + Qwen ranked (RRF 2:1:1) | 14 / 26 | 14 / 26 | 14 / 25 | 14 / 26 | 14 / 26 | 14 / 24 | 14 / 24 |
| same, `timing` first only if 2 of 3 Qwen reads agree (new in v13) | — | — | — | — | 16 / 26 (57% / 93%) | — | — |
| **same + keywords (RRF 2:1:1:0.35, new in v11)** | — | — | **15 / 25 (54% / 89%)** | **16 / 26 (57% / 93%)** | 15 / 26 | — | — |
| same, keyword `timing` vote vetoed by 2 of 3 LLM reads (new in v12) | — | — | — | 16 / 26 (57% / 93%) | 15 / 26 | — | — |
| **same + keywords, `timing` first only if 2 of 3 Qwen reads agree (new in v13)** | — | — | — | — | **17 / 26 (61% / 93%)** | — | — |
| hub shortlist → Qwen, root-cause prompt | 14 / 25 | 13 / 26 | 15 / 25 | 15 / 26 | 14 / 26 | 12 / 23 | 12 / 24 |

- Adding cases changes every case's leave-one-out neighbours, so even SIE-only rows move. On the original 26 cases
  the 4-run 14/25 streak of hub kNN + kNN-shortlist Qwen ended (13/23).
- Both new cases land in the keyword row's top 3; `get_partition` is right at top-1.
- v9 used 133,905 LLM tokens and 2,499.9 credits; 1,972,581 available afterwards (11,408 on hold).
- **Why the 14/25 streak ended.** On the original 26, hub kNN alone fell from 12/22 to 11/21: the new cases entered the neighbour sets of `failed_worker`, `raise_on_incompatible_partitions` and `as_completed_async_for_cancel`, and shifted 4 more by changing CSLS hub scores. Replaying the same Qwen answers with n=26 hub kNN gives 14/25 again, so the drop is in the kNN, not in Qwen.
- **No refinement for n=28 was adopted.** Offline, k (3-9), m (3-8), power (1-16), and down-weighting frequent labels (class balance 0.25-1) either changed nothing or lost cases at n=26 or n=28. The best-looking new fusion (+ root-cause row) gained 1 top-3 at n=28 but lost 1 top-1 and 1 top-3 at n=26, so it was not added.
- **v10 repeats v9 with no code change**: SIE-only rows identical, Qwen rows move 2-6 predictions. Keyword fusion 15/25 (v9: 16/25), 2:1:1 fusion 14/26 both runs. 133,905 LLM tokens, 2,545.4 credits; 1,957,826 available afterwards (23,617 on hold).
- **v11 tested cross-read agreement.** On v9/v10, the two dropouts from the top 3 at n=28 were `task_counter` and `wall_clock`: hub kNN and the kNN-shortlist Qwen read both put `timing` then `concurrency` first, while the ranked and root-cause Qwen reads had `environment` (the label) 2nd. No agreement between reads was a high-precision top-1 signal: hub kNN + root-cause read agreed on 12/28 cases and was right on 6 (50%); every other pair was 22–38%. Breaking ties by Qwen consensus lost 2–4 top-1 cases.
- The v11 row adds the keyword voter (0.35) to the 2:1:1 fusion. Replayed on stored v9 and v10 answers it gave 16/28 / 25/28 both times; live in v11 it gave **15/28 / 25/28**, tying the 1:1:0.35 keyword row of v10. So it is not an improvement. It answers `timing` first on 15 of 28 cases. The root-cause shortlist row reached 15/25 in v11 (13/26 in v10), within Qwen's run-to-run range.
- v11: 133,913 LLM tokens, 2,488.6 credits; 1,953,537 available afterwards (25,418 on hold).
- **v12 diagnosis (offline, stored v9–v11).** `task_counter` and `wall_clock` were already back in the top 3 of every 2:1:1 row; they fell out only in the 1:1 rows, because hub kNN and the kNN-shortlist Qwen read both rank `timing` then `concurrency` first. The v11 row answers `timing` first on 15 of 28 cases (8 are timing); 9 of those are wrong, but 6 of its 15 correct top-1 answers are timing, so cutting timing picks costs more than it saves. Scaling each source's rank-1 vote by its leave-one-out precision lost 3–10 top-1 cases. Other mixes of hub kNN, ranked, root-cause, independent and keyword reads gave at most 15/28 on the held-out v11 answers.
- **v12 row: the keyword voter abstains when it says `timing` first and at least 2 of the 3 LLM reads that don't see the plain kNN shortlist (ranked, root-cause, independent root-cause) put another label first.** Chosen on v9+v10, checked on v11: top-1 unchanged (16, 16, 15 of 28) and top-3 +1 in all three (`no_reconnect`). Live in v12 it gave **16/28 / 26/28, the same predictions as the unguarded v11 row**: the veto fired on `pause_while_spilling` and `no_reconnect` but changed neither top 3 (in `no_reconnect` the replay put concurrency 0.02 ahead of network for rank 3; live, ranks 4–7 of hub kNN and the shortlist read decided it the other way). The replay could not reproduce ranks 4–7, which the saved files did not keep; from v13 on, each row also stores its full ranking (`ranked`).
- In v12 both keyword 2:1:1 rows answer `timing` first on 16 of 28 cases (8 are timing). `task_counter` and `wall_clock` are in their top 3 (rank 3 and rank 2).
- v12: 133,907 LLM tokens, 2,469.6 credits; 1,945,049 available afterwards (31,436 on hold).
- **Why `timing` comes first so often.** Pooled over v11 and v12, the 2:1:1 + keywords row put `timing` first 31 times; 13 were timing. Hub kNN is the main false source: when it says `timing` first the case is timing 2 times in 16 (its rank-1 `timing` is right 1 time in 8 over the 28 cases). The best separator is how many of the three Qwen reads that don't see the plain kNN shortlist (ranked, root-cause, independent root-cause) also say `timing` first: with 0 or 1 of 3, 0 of 11 picks were timing; with 2 or 3 of 3, 13 of 20 were.
- **v13 row: `timing` keeps rank 1 only if at least 2 of those 3 reads agree; otherwise ranks 1 and 2 swap** (`corroborated_first`). Top-3 sets can't change. The rule came from v11+v12, so v13 is its first unseen run: on the 2:1:1 + keywords fusion it gave **17/28 top-1 (61%), 26/28 top-3** vs 15/28 for the same fusion without it, and `timing` first on 9 of 28 instead of 15. It fixed `mixing_clients_same_scheduler`, `compute_per_key` and `pause_while_spilling` and broke `flaky_connect_recover_with_retry` (timing; only 1 of 3 reads said timing). On plain 2:1:1 it gave 16/28 vs 14/28. On the stored v9–v12 answers the same rule would have given 2:1:1 18, 15, 18 and 17 (vs 14 each). `task_counter` and `wall_clock` are unchanged (rank 3 and 2): at least 2 of the 3 reads say `timing` first there too (all 3 for `task_counter`; ranked and independent for `wall_clock`).
- **Exact replay.** v13 is the first run whose rows store the full ranking (`ranked`, 728 of 728 rows; v12 and earlier have only the top 3). Rebuilding all 12 fusion rows from the saved component rankings with `bench.stored_rankings` / `replay_classifier` reproduces every saved full ranking exactly on all 28 cases. `stored_rankings` refuses files without `ranked`, so replays can no longer guess ranks 4–7.
- **Line endings.** 19 `bench/logs/*.log` files and `tests/fixtures/real_ci_steal_twice.log` were committed with mixed CRLF/LF although `.gitattributes` says `*.log text eol=lf`, so git listed them as modified after every checkout, pull and merge. They are now stored with LF (`git add --renormalize`): no content line changed, and `clean_lines`, `query_text()` and `clue_text()` are identical for every case, so SIE cache keys are unchanged. That commit missed `bench/logs/get_partition.log`: `scripts/fetch_failures.py` wrote it with `write_text`, which on
  Windows turned the CRLF of GitHub comment bodies into CR-CR-LF, and `git add --renormalize` only cleans that to CRLF.
  Its CR bytes are now stripped (`query_text()` and `clue_text()` unchanged) and the fetcher writes LF only. The guard in
  `tests/test_repo_hygiene.py` missed it too: it split `git ls-files --eol` on whitespace, so it never saw `eol=lf`.
  It now splits on the TAB before the path and fails if any tracked `eol=lf` file is stored with CRLF or mixed endings.
  On the first pull after commit `8e02832` these 20 files update once (line endings only), and `get_partition.log`
  once more after the fix that strips its CR bytes. A clone that still lists
  them as modified can run `git checkout -- bench/logs tests/fixtures/real_ci_steal_twice.log` (this discards
  local edits to those files).
- v13: 133,913 LLM tokens, 2,731.92 credits (key spend 23,514.78 → 26,246.70); 1,954,577.30 available right
  afterwards with 19,176 on hold, and about ten minutes later 1,973,753.30 available with 0 on hold.
- **Limits of these numbers.** One LLM (`Qwen/Qwen3.8-27B-FP8`), one embedding model (`BAAI/bge-m3`) and 28 cases,
  with 1 `network` case and 4 `nondeterminism` cases. Qwen rows change 1–10 of 28 predictions between identical runs;
  SIE-only rows are deterministic. Every fusion row after v5 was designed after seeing earlier runs, so read single-run
  gains of 1–2 cases as noise until repeated. `task_counter` and `wall_clock` stay wrong at top-1 because hub kNN and
  at least 2 of the 3 independent Qwen reads say `timing`; the 2:1:1 rows keep their label in the top 3.
- **Why replays refuse files without `ranked`.** A fusion reorders labels using every rank, not just the top 3. In v12
  a replay that filled ranks 4–7 by guessing predicted a top-3 gain that the live run did not show, so
  `stored_rankings` raises instead of guessing. v13 and later files replay exactly.
- **Credit accounting.** The per-run figures are the change in the key's total spend during each pass. The key's
  total (26,246.70 after v13) also covers the other experiments here (G, P, R), index builds, smoke tests and any
  other traffic on the same key: spend once rose by about 11 credits in a minute with no benchmark call running.
  v13 cost 2,731.9 for 133,913 tokens; v9–v12 cost 2,469.6–2,545.4 for 133.9k, so per-run cost is not fixed per token.

**Cost:** each full v5-v8 pass used about 126.5k Qwen tokens. SIE key spend: v5 2,538.6, v6 2,319.2, v7 2,310.2,
v8 2,223.5 credits. Available after each run: v5 1,957,970 (35,372 on hold), v6 1,991,022 (no holds), v7 1,981,109
(7,603 on hold), v8 1,974,799 (11,690 on hold).

**Which folder is which:**

| folder | what it is |
|---|---|
| `triage_sie_llm/` | The first full run with SIE-hosted Qwen rows (commit `5cd0c30`): Qwen log + source 35% / 92%, kNN shortlist → Qwen 42% / 92%. The main README cites this one. |
| `triage_sie_llm_v7/` | Hub-corrected kNN rows, `LLM_PROVIDER=sie` Qwen rows, every fusion above, plus the keywords fusion row. 126.5k LLM tokens. Earlier runs v2–v6 are in git history at `f42a884`. |
| `triage_sie_llm_v8/` | v7 + keywords gated on hub/Qwen disagreement. 126.5k LLM tokens. |
| `triage_sie_llm_v9/` | v8 on n=28 (2 cases added). 133.9k LLM tokens. |
| `triage_sie_llm_v10/` | Repeat of v9 (same code, n=28) for run-to-run variance. 133.9k LLM tokens. |
| `triage_sie_llm_v11/` | v10 + the 2:1:1 + keywords fusion row (n=28). 133.9k LLM tokens. |
| `triage_sie_llm_v12/` | v11 + the vetoed-keyword 2:1:1 row (n=28). 133.9k LLM tokens. |
| `triage_sie_llm_v13/` | v12 + two rows where `timing` needs 2 of 3 Qwen reads to stay first; first run with full rankings saved (n=28). 133.9k LLM tokens. **Current.** |

## R. Past-fix retrieval vs BM25 ([retrieval.md](retrieval.md), [rerank4b/retrieval.md](rerank4b/retrieval.md))

n = 22 cases with at least one relevant past fix (ancestors only, no leakage). Here a hit means the past fix
touched the failing test file or a file the real fix touched.

| query | BM25 (no SIE) Hit@3 | SIE dense | SIE dense + Qwen3-Reranker-0.6B | BM25 + SIE dense (RRF) + rerank-0.6B | dense + Qwen3-Reranker-4B |
|---|---|---|---|---|---|
| log | 50% | 45% | 50% | **59%** | 36% |
| log + test source | 55% | 50% | **64%** | **64%** | 59% |

BM25 is a strong baseline here. SIE reranking adds about 2 cases at Hit@3, and the larger 4B reranker was not better.
Don't lead with retrieval as the SIE story.

## What to claim

1. **SIE makes the agent safer, measurably.** A cheap SIE-hosted judge stops 16/16 cheat patterns the regex can't
   see, at 1/32 false flags. SIE `pii-redact` raises secret removal from 77% to 95% before any log leaves the machine.
   Both are "guardrails", which the Infer-a-thon brief lists as an SIE capability.
2. **SIE makes it cheaper and more open.** Hub-corrected SIE kNN gives 46% top-1 / 85% top-3 at zero LLM tokens.
   Fused with an SIE-hosted open model it reaches 54% / 96% (n=26, 4 runs), on par with Claude Opus at 50% / 88%
   (n=26, 1 run). At n=28 the best rows give 54–57% / 89–93% (v9–v12) and 61% / 93% with the v13 `timing` rule
   (1 run, rule chosen on v11+v12; repeat it before quoting it as stable).
3. **SIE doesn't raise the fix rate with a strong model** (12/12 vs 12/12). Say so. It changes *honesty* with weak
   models (see `../results/sie_ab_groq`).

Reproduce (set `SIE_BASE_URL=https://api.superlinked.com` and `SIE_API_KEY`):

```
python scripts/exp_guardrail.py --models Qwen/Qwen3.5-4B,Qwen/Qwen3.8-27B-FP8
python scripts/exp_redact.py
SIE_EMBED_MODEL=BAAI/bge-m3 SIE_RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B python scripts/exp_retrieval.py
LLM_PROVIDER=sie TARGET_REPO=<dask/distributed checkout> SIE_EMBED_MODEL=BAAI/bge-m3 \
  python -m heisenhound.cli bench --mode triage --llm-baseline --index-dir .heisenhound/index_bge --out bench/results_experiments/triage_sie_llm_v14
```

Not tried: DeepSeek-V4.1-Flash on SIE as a judge. Every call timed out at 180 s in this session, so it was dropped.
