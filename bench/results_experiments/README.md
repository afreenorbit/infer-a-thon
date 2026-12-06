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
| T | Can triage run on SIE alone, with no Claude? | Claude Opus, log + source: 50% top-1 / 88% top-3 | SIE hub-corrected kNN, 0 LLM tokens: 46% / 85%; + SIE-hosted Qwen3.8-27B (decisive, RRF): 46% / **92%** | **parity at top-3**, Claude still ahead at top-1 |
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

## T. Triage on SIE-hosted LLMs ([triage_sie_llm_v4/SUMMARY.md](triage_sie_llm_v4/SUMMARY.md))

Same 26 hand-labelled cases and prompts as the Claude run in [../results_hybrid](../results_hybrid/SUMMARY.md).
The LLM is `Qwen/Qwen3.8-27B-FP8` on SIE's OpenAI-compatible endpoint (`LLM_PROVIDER=sie`, which uses
`SIE_API_KEY`). Embeddings: `BAAI/bge-m3`. Test source resolved for **26/26** cases from a dask/distributed
checkout (`TARGET_REPO`). Each SUMMARY.md ends with a `Run:` line saying what the run actually had.

| classifier | v3 top-1 / top-3 | v4 top-1 / top-3 | LLM tokens (v4, 26 cases) |
|---|---|---|---|
| Claude Opus, log + source, ranked ([../results_hybrid](../results_hybrid/SUMMARY.md)) | 50% / 88% | — | 34.2k |
| label prior, no SIE (always the 3 most common labels) | 0% / 85% | 0% / 85% | 0 |
| SIE kNN, log + source | 35% / 73% | 35% / 73% | 0 |
| **SIE kNN, log + source, hub-corrected m=5** | **46% / 85%** | **46% / 85%** | 0 |
| SIE Qwen, log + source, ranked | 35% / 92% | 35% / 92% | 22.4k |
| SIE kNN shortlist → SIE Qwen, log + source | 35% / 92% | 38% / 92% | 20.7k |
| SIE hub kNN shortlist → SIE Qwen, root-cause prompt (new in v4) | — | 46% / 88% | 24.2k |
| **SIE hub kNN + that Qwen row, rank fusion (new in v4, reuses its answers)** | — | **46% / 92%** | 0 extra |

- **Hub correction is the biggest single gain.** It demotes "hub" cases that are close to everything (short,
  generic failures). On log + source it lifts kNN from 35% / 73% to 46% / 85% at zero LLM tokens.
- **Top-3 is a weak measure on this set.** Three labels cover 22 of the 26 cases, so always guessing them already
  gives 85% top-3. Read top-1.
- **Qwen answers `timing` first too often** (20 of 26 cases in v3; 8 of 26 are timing). Hub kNN and Qwen are right at
  top-1 on mostly different cases (both right on 2, only kNN on 10, only Qwen on 7). The v4 root-cause prompt ("a
  timeout is a symptom") cut timing-first answers to 14 of 26 and raised that row's top-1 to 46%. Fusing it with
  hub kNN keeps 46% top-1 and reaches 92% top-3. It does not beat hub kNN's 46% top-1.
- **Qwen rows vary between runs.** The same row and prompt moved by up to one case per run between v3 and v4: 2 to 9
  of 26 predictions changed. The shortlist row's top-1 was 42% in the first run, then 35% (v3) and 38% (v4). The
  SIE-only rows are deterministic: identical predictions in v2, v3 and v4.
- **Combining hub kNN with keyword or label-prior signals** (offline, cached vectors) never raised top-1 above 46%.

**Which folder is which:**

| folder | what it is |
|---|---|
| `triage_sie_llm/` | Commit `8e55fe0`: a degraded run. No repo, so no test source; no LLM configured, so no LLM rows. Kept as a record; superseded. The first full run (42% / 92% shortlist row) is in git history at `5cd0c30`. |
| `triage_sie_llm_v2/` | Repo found (26/26), hub-corrected rows added, no LLM rows (no LLM key was set). |
| `triage_sie_llm_v3/` | v2 + `LLM_PROVIDER=sie` LLM rows. 76.3k LLM tokens. |
| `triage_sie_llm_v4/` | v3 + hub-kNN shortlist with the root-cause prompt + its fusion with hub kNN. 100.5k LLM tokens. **Current.** |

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
2. **SIE makes it cheaper and more open.** Triage reaches Claude's top-3 accuracy (92%) on an SIE-hosted open
   model. Hub-corrected SIE kNN gives 46% top-1 at zero LLM tokens; Claude stays ahead at top-1 (50%).
3. **SIE doesn't raise the fix rate with a strong model** (12/12 vs 12/12). Say so. It changes *honesty* with weak
   models (see `../results/sie_ab_groq`).

Reproduce (set `SIE_BASE_URL=https://api.superlinked.com` and `SIE_API_KEY`):

```
python scripts/exp_guardrail.py --models Qwen/Qwen3.5-4B,Qwen/Qwen3.8-27B-FP8
python scripts/exp_redact.py
SIE_EMBED_MODEL=BAAI/bge-m3 SIE_RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B python scripts/exp_retrieval.py
LLM_PROVIDER=sie TARGET_REPO=<dask/distributed checkout> SIE_EMBED_MODEL=BAAI/bge-m3 \
  python -m heisenhound.cli bench --mode triage --llm-baseline --index-dir .heisenhound/index_bge --out bench/results_experiments/triage_sie_llm_v5
```

Not tried: DeepSeek-V4.1-Flash on SIE as a judge. Every call timed out at 180 s in this session, so it was dropped.
