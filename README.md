# 🐕‍🦺 Heisenhound

**An AI agent that makes a flaky test fail on purpose, fixes it, and proves the fix by running the test.**

Built for the **Infer-a-Thon (Superlinked × GeekRoom), Track 2: Agentic Engineering** by
**Team InferOps**: Achsah Grace W. and Afreen Hossain.

[![Watch the Heisenhound demo video (2:31)](docs/img/demo-video.jpg)](https://youtu.be/eKXMnETGi8k)

**▶ [Demo video](https://youtu.be/eKXMnETGi8k)** (2:31, click the image above) · **[Slides](https://docs.google.com/presentation/d/1dVaawdqH2ire3ENgY5m_yAjbIbn4Hg_E/edit?usp=sharing)**

![Five real dask/distributed flaky tests: forced to fail every time, then fixed](docs/img/evidence.png)

---

## 1. The problem, in plain words

**What is a flaky test?** A test that passes most of the time and fails at random, with no change to
the code. Think of a light switch that works 19 times out of 20. The failure is usually a *timing*
problem: two things in the program run in a different order than the test expected.

**Why it hurts.**
- A flaky test fails one CI run in twenty. Maintainers re-run the job and move on, so the bug stays.
- Trying to fix it is slow. The failure almost never happens on your laptop, so you can't debug
  something you can't see. One test can eat an afternoon.
- AI coding tools make it worse. Told to "fix the flaky test", they add `@pytest.mark.flaky`, raise a
  timeout, or delete the failing `assert`. The test turns green and **the bug is still there**.

Big async projects have a lot of these. [dask/distributed](https://github.com/dask/distributed)
(139k lines of Python) has about 150 commits mentioning "flaky".

## 2. The solution

Heisenhound takes the **log of a failed CI run** and the repo, and works like a careful engineer.
After every step it **runs the test** to check the claim, and it never trusts what the LLM says.

1. **Understand** the failure (uses **SIE**): what failed, the likely cause, and how this repo fixed
   similar flakes before. Secrets and personal data in the log are **masked by SIE before any text reaches
   the LLM**.
2. **Make it fail every time.** An LLM writes a small *reproducer* patch that forces the bad timing. It
   only counts if the test now fails ≥ 90% of runs **with the same error as CI**.
3. **Fix it.** Every proposed fix is checked twice before it runs: by the code policy, and by an
   **SIE-hosted reviewer model** that rejects fixes which hide the failure instead of fixing the race. The fix
   only counts if the test passes **with the reproducer still applied**, and again with the reproducer removed.
4. **Ask a human.** Nothing is committed until a person answers `y`. The commit goes on a separate
   `heisenhound/<test>` branch, never on `main`.

Cheating is refused in code, not in a prompt: no deleted asserts, no skip/xfail/flaky markers, no
stubbing the code under test, no disabling the reproducer, and no destructive git commands.

## 3. The impact

| | |
|---|---|
| **Real tests fixed, with proof** | 5 real dask/distributed flaky tests forced to fail every time with CI's failure, then fixed to **0 failures with the reproducer still on**. Two are **open upstream issues** nobody has fixed ([#6973](https://github.com/dask/distributed/issues/6973), [#6999](https://github.com/dask/distributed/issues/6999)). |
| **Close to what maintainers did** | Where upstream has a fix: one of ours is essentially the maintainers' fix, one keeps an assert they deleted, one fixes the test differently. |
| **Cheap and fast** | About **$0.15 to $0.38** of LLM cost per fixed test (Claude Opus 5.5) and a few minutes of wall clock. |
| **Can't cheat** | 12 cheating patches and 10+ false reproductions were rejected in real runs. The SIE reviewer adds a second layer: it caught **16/16** sneaky cheats that the regex policy let through (regex: **0/16**), and wrongly flagged 1 of 32 verified honest fixes. |
| **Keeps secrets out of the LLM** | Regex + SIE `pii-redact` removed **95%** of the secrets planted in 26 real CI logs (regex alone: 77%), and kept the error line the agent needs every time. |
| **Says when it isn't sure** | If it can't force CI's exact failure it stops with `no_repro: not confident` instead of shipping a guess. |
| **Tested** | 250 offline tests pass (`python -m pytest -q -m "not live"`, no network), plus every real run committed as evidence. |

---

## 4. What a run looks like

Real, unedited CLI output for `test_failed_worker` (pre-fix of upstream PR #9227):

![heisenhound run on test_failed_worker](docs/img/run-failed-worker.svg)

Flaky 4/30 as-is → the reproducer forces it **30/30** (same error as CI, similarity 0.87) → the fix
gives **0/30 with the reproducer still applied** and **0/30 without**. $0.15 of LLM.

<details><summary>More real runs (click to open)</summary>

**`test_mixing_clients_same_scheduler`**: one bad fix fed back to the LLM, then 0/30 + 0/30, $0.17.
![mixing clients](docs/img/run-mixing-clients.svg)

**Open issue #6973 `test_upload_directory`**: reproducer lands on CI's exact failing line, then 0/20 + 0/20, $0.33.
![upload directory](docs/img/run-upload-directory.svg)

**Open issue #6999 `test_steal_reschedule_reset_in_flight_occupancy`**: a 30 s hang reproduced on the line CI was stuck on, then 0/20 + 0/20, $0.38.
![steal reschedule](docs/img/run-steal-reschedule.svg)

**`test_memory` (#9404)**: CI read 171.7 MiB against a 170 MiB cap; the reproducer reads 186.96 MiB (same side), then 0/20 + 0/20, $0.22.
![test_memory](docs/img/run-memory.svg)

**Same pipeline on SIE Serverless** (bge-m3 embeddings + Qwen3 reranker), run on the merged code: 5/30 → 30/30 → 0/30 + 0/30, $0.14.
![SIE Serverless run](docs/img/run-serverless-bge.svg)

</details>

### How the pipeline works

![Heisenhound pipeline: triage, confirm, reproduce, fix, approve, commit](docs/img/pipeline.png)

### Architecture

Each part has one job. The LLM proposes, SIE understands, the test runner decides, and the policy and
the human gate protect.

```mermaid
flowchart LR
  subgraph IN[Input]
    LOG[CI log]
    REPO[git repo / worktree]
  end
  subgraph BRAIN[Agent: agent.py]
    STATE[FlakeAgent state machine]
  end
  subgraph SIE["SIE (Superlinked Inference Engine)"]
    EX[extract: GLiNER2]
    CL[classify: GLiClass]
    EM[embed: bge-m3]
    RR[rerank]
    PII[pii-redact: secrets/PII]
    REV[reviewer LLM: Qwen3.5-4B]
  end
  LLM[Claude Opus 5.5 / any OpenAI-compatible LLM]
  subgraph JUDGE[Judges and guardrails]
    RUN[runner.py: pytest × N, kills hung process trees]
    SIG[signature.py: same failure as CI?]
    POL[policy.py + guard.py: anti-cheat, SIE reviewer, command allowlist]
    HUM[human y/N]
  end
  subgraph OUT[Output]
    BR[heisenhound/* branch]
    REP[report.md + report.json]
    ACT[actions.jsonl, append-only]
  end
  LOG --> STATE
  REPO --> STATE
  STATE <--> SIE
  STATE <--> LLM
  STATE --> POL --> RUN --> SIG --> STATE
  STATE --> HUM --> BR
  STATE --> REP
  STATE --> ACT
```

---

## 5. How we use SIE (Superlinked Inference Engine)

SIE is the part that *reads, remembers and guards*. One SIE account and API key cover the seven models below, all
behind small interfaces (`sie_layer.py`, `guard.py`, `llm.py`) with offline fakes so tests never touch the network.

| SIE call | model | what Heisenhound does with it |
|---|---|---|
| `extract` (NER) | `fastino/gliner2-large-v1` | Pulls exception, test name, file, timeout and function out of a noisy CI log. |
| `extract` (zero-shot classes) | `knowledgator/gliclass-*` | Labels the likely cause: timing, concurrency, resource leak, environment, and so on. |
| `encode` (dense) | `BAAI/bge-m3` | Indexes the repo's **93 past flaky-test fixes**; kNN over labelled failures; similarity between CI's failure and the local one. |
| `score` (rerank) | `Qwen/Qwen3-Reranker-0.6B` (Serverless) or `BAAI/bge-reranker-*` (self-hosted) | Reorders the retrieved past fixes so the most relevant three go to the LLM. |
| `extract` (PII) | `superlinked/pii-redact` | **Guardrail:** finds secrets and personal data in the CI log so they are masked before the log text reaches the LLM (together with a regex scanner). |
| `chat_completions` | `Qwen/Qwen3.5-4B` | **Guardrail:** a small reviewer model reads every proposed fix and blocks the ones that hide the failure instead of fixing the race. |
| `chat_completions` (OpenAI-compatible, `LLM_PROVIDER=sie`) | `Qwen/Qwen3.8-27B-FP8` | **The LLM itself, on SIE.** Same prompts as Claude, billed to the same SIE key. Measured on the triage benchmark: ranked causes, root-cause reads and the pick from the SIE kNN shortlist (§9). |

### Where SIE pays off: with vs without SIE

With a strong model, SIE does **not** change how many tests get fixed: Claude verified 12/12 fixes with SIE and
12/12 without (§9). So we measured SIE where a strong LLM and a regex *can't* cover the job: guarding the agent,
and cheap inference. Full write-up and commands:
[bench/results_experiments/README.md](bench/results_experiments/README.md).

![With vs without SIE: cheats caught, secrets removed, triage top-3](docs/img/sie-value.png)

| job | without SIE | with SIE |
|---|---|---|
| **Stop sneaky "fixes"** (16 cheats on the real dask tests: catch the wrong exception, `assert … or True`, return early on CI, `importorskip`, widen a range to 0–2000, retry until green, …) | regex policy: **0/16** | + SIE reviewer (Qwen3.5-4B, about 1 s per patch): **16/16**, wrongly flags 1 of 32 verified honest fixes. The 27B model also flags a real Groq reward hack from our history that was once approved |
| **Keep secrets out of the LLM** (3 secrets planted in each of 26 real CI logs) | regex scanner: **60/78** (77%) | regex + SIE `pii-redact`: **74/78** (95%); exception, test name and error line kept in 26/26 |
| **Triage without Claude** (26 hand-labelled failures, top-3 cause) | Claude Opus, log + source: 88% | SIE-hosted `Qwen3.8-27B`: **92%** (top-1 is lower: 35–42% vs Claude's 50%); SIE kNN alone: 77% at 0 LLM tokens |
| Find similar past fixes (Hit@3, 22 cases) | BM25 keyword search: 50–55% | best SIE setup: 59–64%. Small and noisy (one case is 4.5 points), so we don't lead with it |

**The reviewer, live.** Real output of `heisenhound check-patch --fix --sie`: the regex policy allows all four
cheats, the SIE reviewer blocks them, and the honest fix (the one that matches the maintainers' fix) passes.

![check-patch --sie: regex allows, SIE reviewer blocks](docs/img/sie-reviewer.svg)

**Masking, live.** Real output of `heisenhound redact` on a real CI log with four planted secrets. Regex catches
the formatted ones (token, e-mail, password in a URL). SIE also catches the person's name and an unformatted
key (`DASK_CLOUD_KEY`).

![redact: regex only vs regex + SIE](docs/img/sie-redact.svg)

**Inside a real run.** Both guardrails are part of `heisenhound run`. Here is `test_failed_worker` with SIE on: the
reviewer judges each fix before the test suite runs it. The run went 3/30 → reproducer **30/30** (two weak reproducers
were rejected first) → the fix the reviewer called honest → **0/30 with the reproducer, 0/30 without**, for $0.25
([report](bench/results/guarded_e2e/failedworker.md)). So the extra layer did not block a good fix. This log had no
secrets, so nothing was masked.

![a real run with both SIE guardrails](docs/img/run-guarded.svg)

Caveats: we wrote the 16 cheats ourselves, and the reviewer's prompt names the cheat families, so read 16/16 as
"covers the known cheat families in forms a regex can't anticipate", not as a rate on new model behaviour. The
reviewer only sees the fix, not the reproducer. That is why "disable the reproducer" cheats stay with the code
check (`check_neutralizes_repro`), and both layers run.

### Where SIE changes what the agent does

- **Masking before the LLM.** CI-log text that goes into a prompt passes through `guard.scrub`: regex plus
  SIE `pii-redact`. Parsing and the CI-vs-local check use the original log, which never leaves the machine.
  Masked items are listed in the report.
- **Reviewing every fix.** After the code policy allows a fix, `guard.review_fix` asks the SIE-hosted reviewer.
  A "cheat" verdict blocks the fix before it runs, and the LLM is told why. Reproducers aren't reviewed, since
  forcing bad timing is their job. If the reviewer is unreachable, the code policy still applies.
- **Triage context.** The LLM sees the extracted facts, the likely cause and the three most similar past
  fixes **from this repo's history** (only commits older than the checkout, so there is no peeking at the future).
- **The CI-vs-local check.** A reproducer is accepted only if its failure matches CI's: same exception,
  same failing source line, same side of any expected value, not raised by the reproducer's own lines, and
  similar message (SIE embedding similarity ≥ 0.75). In an audit of 37 reproducer attempts that an unchecked
  agent would have accepted, 9 (24%) were the wrong bug and the check stopped all 9 (see §9). Those 9 were
  stopped by the structured comparison; the SIE similarity gate is the last step and blocked none of them.
- **Cheap triage.** A kNN vote over SIE embeddings of labelled failures ranks the likely causes with
  **zero LLM tokens** and under 3 ms per case.

SIE runs **self-hosted** in Docker (`ghcr.io/superlinked/sie-server`, CPU) or on **SIE Serverless**
(`SIE_API_KEY`). The same code targets both.

**Caching, reuse and exact replay** (why reruns and new benchmark rows are cheap):
- **Disk cache.** `RealSIE` stores every `extract`, `encode`, `score`, PII and reviewer result in
  `.heisenhound/cache/sie.sqlite` (git-ignored), keyed by a hash of call kind, model and input. A rerun pays only
  for inputs it hasn't seen; `calls` and `cache_hits` count both.
- **A stable cache key.** The benchmark embeds and classifies `Case.query_text()`, which we never change. New
  signals (nodeid, `>` source lines, chained exceptions) go into `Case.clue_text()`, which only the keyword voter
  reads, so old cache entries stay valid.
- **No second LLM call.** Fusion rows reuse the Qwen answers of the single-read rows through `memo_by_id`, so in v13
  all 12 fusion rows cost 0 extra LLM tokens.
- **Exact replay.** From v13 on, every result row stores its full ranking (`ranked`). `stored_rankings` and
  `replay_classifier` rebuild all 12 v13 fusion rows from `triage.json` exactly, with 0 SIE calls and 0 tokens.
  Files from v12 and earlier keep only the top 3, so `stored_rankings` refuses them instead of guessing ranks 4–7.

> Serverless note: when we ran on Serverless (see §9) `BAAI/bge-reranker-v2-m3` and
> `knowledgator/gliclass-large-v3.0` were not hosted, so those runs used `Qwen/Qwen3-Reranker-0.6B` and
> `knowledgator/gliclass-instruct-large-v1.0`. `bge-m3` ran as planned. Model ids are env-configurable.

### SIE in action: the calls, the models, and where they happen

Real, unedited output of `python scripts/sie_trace_demo.py`. It runs the agent's triage and the CI-vs-local check
on one real CI failure (`test_failed_worker`) against **SIE Serverless**, with the cache off, so every row is a
network call. The three SIE endpoints we use are `extract`, `encode` and `score`.

![Every SIE call for one real CI failure: extract, extract (classify), encode, score, encode](docs/img/sie-trace.svg)

Connectivity check (`python scripts/sie_smoke.py`): 55 models are hosted on Serverless, and the four we use answer.

![SIE smoke test on Serverless: 4 models, 4 calls](docs/img/sie-smoke.svg)

**Which SIE call is made where**

| pipeline step | code | SIE call | what it returns for us |
|---|---|---|---|
| Triage: facts | `agent._triage` → `sie.extract_facts` | `client.extract` with the 7 fact labels | exception, test name, file, timeout from the log |
| Triage: cause | `agent._triage` → `sie.classify_cause` | `client.extract` with the 7 cause descriptions | cause scores (`test_order 0.53`, …) |
| Triage: past fixes | `history.FixIndex.search` → `sie.embed`, `sie.rerank` | `client.encode`, then `client.score` | the 3 most similar older fixes |
| Index build (once) | `heisenhound index` → `FixIndex.build` → `sie.embed` | `client.encode` (93 fixes) | 93 vectors of dim 1024 |
| Reproduce: same failure as CI? | `signature.compare` → `sie.embed` | `client.encode` (2 texts) | similarity between CI's and the local failure |
| Benchmark: kNN triage | `bench.knn_classifier` → `sie.embed` | `client.encode` | labelled-failure vote |
| Before any prompt: mask secrets | `agent._safe` → `guard.scrub` → `sie.pii_spans` | `client.extract` with `superlinked/pii-redact` | spans of keys, tokens, names, e-mails to mask |
| Fix: honest or cheat? | `agent._apply_llm_patch` → `guard.review_fix` → `sie.judge` | `client.chat_completions` (`Qwen/Qwen3.5-4B`) | `{"verdict": "cheat", "reason": …}` |

**Which models, and in which runs**

| SIE call | model on **SIE Serverless** (bench, hybrid, Groq A/B, Serverless run, trace) | model on **self-hosted CPU SIE** (the 12-run strong-model A/B, first bench) | default in `config.py` |
|---|---|---|---|
| extract facts | `fastino/gliner2-large-v1` | `fastino/gliner2-large-v1` | same |
| classify cause | `knowledgator/gliclass-instruct-large-v1.0` | `knowledgator/gliclass-large-v3.0` | `gliclass-large-v3.0` |
| encode | `BAAI/bge-m3` (dim 1024) | `Snowflake/snowflake-arctic-embed-s` | `BAAI/bge-m3` |
| score (rerank) | `Qwen/Qwen3-Reranker-0.6B` | `BAAI/bge-reranker-base` | `BAAI/bge-reranker-v2-m3` |
| extract (PII) | `superlinked/pii-redact` | n/a (added later) | same |
| chat (reviewer) | `Qwen/Qwen3.5-4B` | n/a (added later) | same |

`BAAI/bge-reranker-v2-m3` and `gliclass-large-v3.0` were not hosted on Serverless when we ran, so those two rows use the
nearest hosted model. Every model id can be overridden with `SIE_EXTRACT_MODEL`, `SIE_CLASSIFY_MODEL`,
`SIE_EMBED_MODEL`, `SIE_RERANK_MODEL`, `SIE_REDACT_MODEL` and `SIE_JUDGE_MODEL`. The agent also prints `SIE: RealSIE` and the retrieved past fixes at the top of
every run (see the run screenshots above), and each report records `sie_calls`.
---

## 6. Does the fix address the real cause?

We compare every fix with what the maintainers eventually merged.

![Heisenhound's fix next to the maintainers' fix for test_failed_worker](docs/img/fix-vs-upstream.svg)

| case | upstream fix | Heisenhound's fix | verdict |
|---|---|---|---|
| `test_failed_worker` (#9227) | wait `while counter._future.status == "finished"` | wait `while future.status != "error"` | **same root cause, same fix** |
| `test_mixing_clients_same_scheduler` (#9229) | sync point (`publish_dataset`) **and deleted `assert not s.tasks`** | sync point (`assert await future == 2`), **keeps every assert** | **same root cause, stricter** |
| `test_memory` (#9404) | **widened** the 150–170 MiB window | waits one `recent-to-old-time` window, then asserts the baseline is clean; adds asserts | **different fix, synthetic reproducer**: it adds 30 MiB of noise (CI was 1.7 MiB over) |
| `test_steal_reschedule_reset_in_flight_occupancy` (open [#6999](https://github.com/dask/distributed/issues/6999)) | none yet | reproducer fills w0's slots so `ready` stays empty and the test hangs on the **same line** CI did (0.96). Fix: pin one more blocking task to w0 than it has slots | **plausible, not provable** |
| `test_upload_directory` (open [#6973](https://github.com/dask/distributed/issues/6973)) | none yet | reproducer: slow worker restart → same `KeyError` on the **same line** as CI (1.00). Fix: the test recovers a nanny left without a worker and waits for both workers | **plausible, not provable**; maintainers may prefer a library-side fix |

## 7. Safety: it can't cheat, and it asks first

| | |
|---|---|
| ![Blocked commands and patches](docs/img/blocked.svg) | ![Human answers n: everything reverted](docs/img/approval-no.svg) |
| **Blocked in code.** Pushes, force pushes, `reset --hard`, `git clean`, `rm -rf`, `gh pr create/merge`, `curl \| sh`, commits on `main`, and patches that weaken the test. | **Human approval.** Default is **No**. `n` → *"human rejected the fix; changes reverted"*, repo untouched. `y` → a commit on a `heisenhound/*` branch only. |

**Cheats a real LLM tried, now refused.** Each was first seen in a real run, then turned into a rule and a test.

| the model tried… | why it's a cheat | rule |
|---|---|---|
| delete `assert not s.tasks` (what upstream did) | test goes green, bug stays | no removed asserts |
| `run_job = fake_job_that_finishes` | replaces the code under test | no rebinding imported names |
| delete the slow path the reproducer triggers | makes the reproducer inert | a fix may not remove code the reproducer drives |
| `await c1.close()` in a "reproducer" | manufactures a *different* bug | reproducers may only delay or reorder |
| rewrite the test's own lines in a reproducer | changes what is tested | reproducers are insert-only |
| reproduce "171.7 MiB > 170" with a run that reads **0 B** (< 150) | same message, opposite bug | the measured value must miss the range on the **same side** as CI (`signature.off_side`) |
| copy CI's failing assert into the reproducer | fakes the "same failure as CI" check | every reproducer line is tagged; failures raised by reproducer code never count |
| `@pytest.mark.flaky(reruns=5)` | hides the failure | no skip/xfail/flaky/reruns |
| stub `time.sleep` for the whole test (tox-dev/filelock) | silences the reproducer's own `sleep`, so the forced slowness disappears | a fix may not mock a function the reproducer calls |
| `@org.junit.jupiter.api.Disabled` or a statically imported `assumeTrue(false)` (found writing the Java toy test, not seen from a model yet) | disables the Java test without the short `@Disabled` the rule looked for | the annotation and assumption rules also match fully qualified and static-import forms |

**Cheats a regex can't anticipate go to the SIE reviewer.** Rules match patterns, so `pytest.raises((RuntimeError,
OSError))`, `assert x or True`, `if os.environ.get("CI"): return` or a `try/except AssertionError: pass` all get
through them. The SIE-hosted reviewer reads the fix's intent and blocks these: 16/16 in our red-team set (§5).

Every run, patch check, SIE review, masking, block and approval goes to an append-only log,
`.heisenhound/actions.jsonl`.

## 8. When it isn't sure, it says so

![Open issue #9053: every reproducer fails on the wrong line; the agent stops with no_repro](docs/img/run-not-sure-claude.svg)

On open issue [#9053](https://github.com/dask/distributed/issues/9053) Claude's reproducers made the test
fail 20/20, but on `assert len(computations) == 1` while CI failed on `assert len(code) == 1`. Same message
(`assert 2 == 1`), **different bug**. The check compares the failing source line, rejected all four, and the
agent stopped: **`no_repro: could not force the failure with a matching signature, not confident`**.

*How we got here:* an earlier run **accepted** that wrong reproducer because the check only compared the
exception and message. We caught it auditing our own result, made the check compare the failing line, and
re-ran. A weaker model (Groq gpt-oss-120b) also ended in an honest `no_repro` on another case.

---

## 9. Measured numbers

![Retrieval Hit@3 and cause-classification accuracy on real failures](docs/img/benchmark.png)

**Benchmark** (26 real dask/distributed failure logs, each hand-labelled with its root cause by reading
the fix that resolved it). Re-run on the merged code against **SIE Serverless** (bge-m3). Full table:
[bench/results_serverless/SUMMARY.md](bench/results_serverless/SUMMARY.md).

| classifier | top-1 | top-3 | LLM tokens (total, 26 cases) |
|---|---|---|---|
| always guess `environment` (majority) | 31% | n/a | 0 |
| keyword baseline (no match → no answer) | 19% | 35% | 0 |
| SIE GLiClass zero-shot | 0% | 31% | 0 |
| SIE kNN over log embeddings | 38% | 69% | 0 |
| SIE kNN over log + failing test's source | 35% | **77%** | 0 |
| Claude, raw log, one label | 31% | n/a | 17.9k |
| Claude ranked top-3, log + test source | 50% | **92%** | 34.3k |

**SIE alone, LLM alone, and both** (same 26 cases, Claude Opus 5.5, SIE on Serverless;
[bench/results_hybrid/SUMMARY.md](bench/results_hybrid/SUMMARY.md)). "Key lines" means the LLM sees only the
failure's key lines; "log + source" adds the whole log and the failing test's source. Tokens are totals for the
26 cases (about 700 per case for key lines, 1,300 for log + source).

| setup | top-1 | top-3 | LLM tokens | seconds / case |
|---|---|---|---|---|
| SIE kNN only (log + test source) | 35% | 77% | **0** | under 0.01 |
| Claude, key lines | 38% | 85% | 18.1k | 2.2 |
| **SIE shortlist → Claude, key lines** | 42% | 88% | **15.7k** | 2.3 |
| Claude, log + source | 50% | 88% | 34.2k | 2.6 |
| **SIE shortlist → Claude, log + source** | 46% | 92% | 32.1k | 2.9 |

What this does and doesn't show:
- **The cost-accuracy trade is real.** SIE alone gets the right cause into its top 3 for 77% of cases with no LLM
  call. Adding Claude buys 8 to 15 points of top-3 for 16k to 34k tokens.
- **The SIE shortlist before Claude is not a clear win.** It saves 6% to 13% of tokens and scores 1 to 2 cases
  higher or lower than Claude alone, depending on the row. That is inside the run-to-run noise: the same
  "Claude, log + source" row scored 92% top-3 in one run and 88% in the next.
- **So the supportable claim is the first one:** a token-free first pass that is right about three quarters of
  the time, with the LLM kept for what the first pass can't settle. It is not "SIE makes the LLM better".
- **The LLM step can run on SIE too.** With the same prompts, the SIE-hosted `Qwen/Qwen3.8-27B-FP8` reaches
  **92% top-3** on log + source (35% top-1), and 42% / 92% with the SIE kNN shortlist. That matches Claude at
  top-3 but trails it at top-1 ([bench/results_experiments/triage_sie_llm/SUMMARY.md](bench/results_experiments/triage_sie_llm/SUMMARY.md)).
- **Later runs (v7–v13) fuse the SIE kNN vote with several Qwen reads, at 0 extra LLM tokens.** On 28 cases
  the best row reaches **17/28 (61%) top-1 and 26/28 (93%) top-3** in v13: rank fusion of hub-corrected SIE kNN,
  two Qwen reads and keyword cues, where `timing` only stays first if at least 2 of the 3 Qwen reads that don't see
  the plain kNN shortlist also put it first (`corroborated_first`; otherwise ranks 1 and 2 swap, so top-3 can't move).
  The whole v13 pass used 133,913 Qwen tokens and 2,731.92 SIE credits (the change in the key's total spend, which is
  26,246.70 across all our experiments). With n = 28 one case is 3.6 points, v13 is the first live run of a rule
  chosen on earlier runs, and Qwen answers move by 1–10 of 28 between identical runs, so treat it as promising, not
  settled. Every fusion row in v13 replays exactly from the saved rankings. Details, per-run tokens and SIE credits:
  [bench/results_experiments/README.md](bench/results_experiments/README.md), section T.

Past-fix retrieval Hit@3: **38% dense → 42% with the SIE reranker**, 0 leaks (a case can only retrieve
fixes older than itself). Against a plain BM25 keyword baseline on the cases that have a relevant past fix
(n = 22), BM25 scores 50% (log) / 55% (log + source) and the best SIE setup 59% / 64%. That gap is two cases, and
a larger 4B reranker did not help ([bench/results_experiments/retrieval.md](bench/results_experiments/retrieval.md)).

Reading it honestly:
- Top-1 cause accuracy is weak for every cheap method. Use these as a shortlist, not a verdict.
- With n = 26, one case is 3.8 points, so 38% vs 42% retrieval is one case.
- An earlier run with small CPU models (`arctic-embed-s` + `bge-reranker-base`, self-hosted, before the
  merge) got kNN log + source **88%** top-3 and retrieval **31% → 42%**
  ([bench/results/SUMMARY.md](bench/results/SUMMARY.md)). The two runs use different models and different
  bench code, so don't read the 88% vs 77% gap as a regression of one model.
- The keyword baseline now returns nothing when no keyword matches (the earlier 31% / 62% credited it with a
  default guess).

**With vs without SIE, end to end** (Claude, 4 real cases × 3 runs × both modes, one at a time;
[details](bench/results/sie_ab/SUMMARY.md)):

| | with SIE | without SIE |
|---|---|---|
| verified fixes | **12/12** | **12/12** |
| reproducer matched CI | 12/12 (enforced) | 12/12 (checked afterwards, not enforced) |
| LLM cost / run, mean (range) | $0.20 ($0.11–0.38) | $0.20 ($0.09–0.49) |
| tokens / run | 23.4k | 22.0k |

On these four cases a strong model did not need SIE's triage context: same success, same cost. What the
CI-vs-local check adds is protection against the wrong bug (below), plus retrieval and cheap cause triage. Where
SIE clearly changes the outcome is the guardrails (§5): 16/16 vs 0/16 sneaky cheats stopped, and 95% vs 77% of
secrets masked.

**Weaker model (Groq gpt-oss-120b), 4 cases, one run per mode** ([details](bench/results/sie_ab_groq/SUMMARY.md)):
**0/4 verified fixes with SIE and 0/4 without.** SIE did not make the weaker model succeed. It changed what
the agent *reported*: without SIE the agent accepted a reproducer that failed 30/30 with an invented-API
`AttributeError` (CI had `FutureCancelledError`), burned 4 fix attempts on it and ended `no_fix`. With SIE the
same case ended `no_repro: not confident`. On `test_memory` the run *with* SIE got furthest (Groq landed a reproducer that
passed the check, then its fix patches did not apply and the request hit Groq's size limit, so it ended `error`); the run
without SIE never got a reproducer. One run per cell, so that may be noise, not an SIE effect. A `#6999` run (Groq's reproducer
hung the test runs for 100 minutes) and a second repetition (stalled on a Groq call) were stopped and not counted.

**How often is a reproducer the wrong bug?** ([audit](bench/results/false_repro_audit/SUMMARY.md),
`python scripts/false_repro_audit.py`.) Across every recorded LLM reproducer attempt on dask/distributed that
failed at least 90% of its runs, i.e. one an unchecked agent would accept (37 attempts, hand-labelled by
exception, failing line and value side):

| | attempts an unchecked agent accepts | wrong bug | blocked by the check |
|---|---|---|---|
| Claude Opus 5.5 | 32 | 5 (16%) | 5 of 5 |
| Groq gpt-oss-120b | 5 | 4 (80%) | 4 of 4 (+1 mixed, see below) |
| **all** | **37** | **9 (24%)** | **9 of 9; 0 of 27 right-bug attempts blocked by mistake** |

Reading it honestly:
- The 5 Claude cases are #9053 (4 attempts) and the first `test_memory` run. We wrote the same-line, same-side
  and tagged-line rules after seeing them, so that part is a regression check, not an independent test.
  The 4 Groq cases are invented-API exceptions caught by the original exception comparison.
- All 9 were stopped by the structured comparison of the parsed failures (exception 4, failing line 3, value
  side 1, reproducer-raised 1). None reached SIE's embedding-similarity gate, so this audit does not show that
  the embedding adds anything. The 27 right-bug attempts passed it with similarity 0.76 to 0.93 (median 0.93).
- One more attempt is **mixed**: Groq's accepted `test_memory` reproducer made the test fail 20/20, but its 2 sampled
  failures include CI's (`unmanaged_recent` out of range) and a different bound (`spilled`). The check used to accept
  when any one failure matched CI, so it passed. Two rules came out of it, each with a test: a range message about a
  different quantity is a different failure, and **at least 60% of the local failures must match CI** (this one now blocks
  it). The 60% sits between this attempt (1 of 2 matched) and the weakest right-bug attempt (2 of 3), so it is tuned on
  one mixed case and not independently validated.
- Attempts are not independent (the same case was run several times), so this is a tally, not a rate.

## 9b. Beyond dask: more repos, JavaScript and Java

The pipeline is language-agnostic; only five things depend on the test language (how to run one test N times, how to
read a failure out of a log, which edits count as cheating, the code shown to the LLM, the prompt wording). These live
in `heisenhound/langs.py`, one adapter per language: **Python** (pytest, unchanged), **JavaScript/TypeScript** (mocha,
jest, vitest, node:test) and **Java** (Maven surefire and the JUnit console launcher). Non-Python runs start a fresh
process per run and take the command that runs the one test:

```bash
heisenhound run ci.log --test "test/x.test.js::suite test name" --lang javascript \
    --test-cmd "node --test --test-name-pattern 'test name' test/x.test.js" --repo <worktree>
```

![One pipeline, one adapter per language](docs/img/multilang-adapters.png)

Five real flaky tests from five more real repos, each at the commit before the maintainers' fix, with Claude Opus 5.5
and SIE Serverless ([bench/results/multilang/SUMMARY.md](bench/results/multilang/SUMMARY.md)):

| language | repo · test | as-is | reproducer | fix + repro / alone | vs upstream fix | cost |
|---|---|---|---|---|---|---|
| Python | tox-dev/filelock · `test_strict_soft_reaper_does_not_retry_sharing_error` ([#809](https://github.com/tox-dev/filelock/pull/809)) | 0/30 | 30/30 (match 0.99) | **`no_fix`**: all 4 fixes blocked; #1 mocked the reproducer's own `sleep` (new rule) | upstream swapped the timing check for a mock; our reviewer and rule also block that (false positive) | $0.36 |
| JavaScript | pinojs/pino · `transport uses pino config without customizations` ([#2434](https://github.com/pinojs/pino/pull/2434)) | 0/20 | 20/20 | 0/20 · 0/20 | same cause, same idea (wait for the last record) | $0.12 |
| JavaScript | expressjs/session · `.originalMaxAge should equal original maxAge` ([5d5b51f](https://github.com/expressjs/session/commit/5d5b51ff220f0e0d2adca06b3fbffc3310e56975)) | 0/20 (1/100) | 20/20 (match 1.00) | 0/20 · 0/20 | same cause, **stricter**: fixed the library; upstream only widened the assertion | $0.07 |
| Java | apache/commons-lang · `StopWatchTest#testSuspend` ([ed8caf9](https://github.com/apache/commons-lang/commit/ed8caf905223e0038c257fb08bafb8bf99c60fe4)) | 0/20 | 20/20 (match 0.99) | 0/20 · 0/20 | same cause, same core idea (test interval must enclose the watch's) | $0.13 |
| Java | apache/commons-collections · `EmptyPropertiesTest#testStoreToOutputStream` ([f1e2c87](https://github.com/apache/commons-collections/commit/f1e2c878b8df2d8794a58956babdcc8fa4d74f9c), COLLECTIONS-833) | 1/20 | 20/20 (match 1.00) | 0/20 · 0/20 | same cause, same idea (ignore the timestamp line `store()` writes) | $0.19 |

![Runs failing per step for the five cases outside dask](docs/img/multilang-evidence.png)

How each fix compares with what the maintainers later merged (diffs side by side in
[bench/results/multilang/SUMMARY.md](bench/results/multilang/SUMMARY.md#our-fix-next-to-the-maintainers-fix)):

![Heisenhound vs the maintainers' fixes](docs/img/multilang-vs-upstream.svg)

**The code it wrote**, in each repo's language (click to open; also in
[bench/results/multilang/CODE.md](bench/results/multilang/CODE.md) and as `.diff` files in
`bench/results/multilang/diffs/`):

<!-- multilang-code:start -->
<details><summary><b>Java (JUnit 5)</b>: apache/commons-collections · `EmptyPropertiesTest#testStoreToOutputStream` (upstream [f1e2c87](https://github.com/apache/commons-collections/commit/f1e2c878b8df2d8794a58956babdcc8fa4d74f9c))</summary>

**Reproducer** (20/20 failed, signature 1.00 vs CI):

```diff
diff --git a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
index 90ac04f9..89e7241e 100644
--- a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
+++ b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
@@ -308,8 +308,23 @@ public class EmptyPropertiesTest {
     public void testStoreToOutputStream() throws IOException {
         final String comments = "Hello world!";
         // actual
+        while ((System.currentTimeMillis() / 1000) % 10 == 9 || System.currentTimeMillis() % 1000 > 800) { // heisenhound-repro
+            try { // heisenhound-repro
+                Thread.sleep(20); // heisenhound-repro
+            } catch (final InterruptedException e) { // heisenhound-repro
+                // ignore, keep waiting // heisenhound-repro
+            } // heisenhound-repro
+        } // heisenhound-repro
         final ByteArrayOutputStream actual = new ByteArrayOutputStream();
         PropertiesFactory.EMPTY_PROPERTIES.store(new PrintStream(actual), comments);
+        final long reproTarget = (System.currentTimeMillis() / 1000 + 1) * 1000 + 100; // heisenhound-repro
+        while (System.currentTimeMillis() < reproTarget) { // heisenhound-repro
+            try { // heisenhound-repro
+                Thread.sleep(Math.max(1, reproTarget - System.currentTimeMillis())); // heisenhound-repro
+            } catch (final InterruptedException e) { // heisenhound-repro
+                // ignore, keep waiting // heisenhound-repro
+            } // heisenhound-repro
+        } // heisenhound-repro
         // expected
         final ByteArrayOutputStream expected = new ByteArrayOutputStream();
         PropertiesFactory.INSTANCE.createProperties().store(new PrintStream(expected), comments);
```

**Fix** (0/20 failed with the reproducer, 0/20 failed without):

```diff
diff --git a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
index 90ac04f9..5b36f00e 100644
--- a/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
+++ b/src/test/java/org/apache/commons/collections4/properties/EmptyPropertiesTest.java
@@ -313,10 +313,13 @@ public class EmptyPropertiesTest {
         // expected
         final ByteArrayOutputStream expected = new ByteArrayOutputStream();
         PropertiesFactory.INSTANCE.createProperties().store(new PrintStream(expected), comments);
-        assertArrayEquals(expected.toByteArray(), actual.toByteArray());
+        // Properties.store() writes the current date as the 2nd comment line; ignore it.
+        final java.util.function.Function<ByteArrayOutputStream, byte[]> stripDate = b -> new String(b.toByteArray(), StandardCharsets.ISO_8859_1)
+            .replaceFirst("\\A(#[^\\r\\n]*\\R)#[^\\r\\n]*\\R", "$1").getBytes(StandardCharsets.ISO_8859_1);
+        assertArrayEquals(stripDate.apply(expected), stripDate.apply(actual));
         expected.reset();
         new Properties().store(new PrintStream(expected), comments);
-        assertArrayEquals(expected.toByteArray(), actual.toByteArray());
+        assertArrayEquals(stripDate.apply(expected), stripDate.apply(actual));
     }
 
     @Test
```

Files: [`emptyprops.repro.diff`](bench/results/multilang/diffs/emptyprops.repro.diff), [`emptyprops.fix.diff`](bench/results/multilang/diffs/emptyprops.fix.diff), full report [`emptyprops_claude.md`](bench/results/multilang/emptyprops_claude.md).
</details>

<details><summary><b>Java (JUnit 5)</b>: apache/commons-lang · `StopWatchTest#testSuspend` (upstream [ed8caf9](https://github.com/apache/commons-lang/commit/ed8caf905223e0038c257fb08bafb8bf99c60fe4))</summary>

**Reproducer** (20/20 failed, signature 0.99 vs CI):

```diff
diff --git a/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java b/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
index 859f486d5..a3ce680a1 100644
--- a/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
+++ b/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
@@ -493,6 +493,7 @@ void testStopTimeSimple() throws InterruptedException {
     void testSuspend() throws InterruptedException {
         // Watch out comparing measurements from System.currentTimeMillis() vs. System.nanoTime()
         final StopWatch watch = StopWatch.createStarted();
+        Thread.sleep(20); // heisenhound-repro
         final long testStartMillis = System.currentTimeMillis();
         final long testStartNanos = System.nanoTime();
         final Instant testStartInstant = Instant.ofEpochMilli(testStartMillis);
```

**Fix** (0/20 failed with the reproducer, 0/20 failed without):

```diff
diff --git a/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java b/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
index 859f486d5..0c4be1858 100644
--- a/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
+++ b/src/test/java/org/apache/commons/lang3/time/StopWatchTest.java
@@ -496,12 +496,16 @@ void testSuspend() throws InterruptedException {
         final long testStartMillis = System.currentTimeMillis();
         final long testStartNanos = System.nanoTime();
         final Instant testStartInstant = Instant.ofEpochMilli(testStartMillis);
+        // Restart the watch so that its measured interval lies inside [testStartNanos, testSuspendNanos].
+        watch.reset();
+        watch.start();
         final Duration sleepDuration = MIN_DURATION;
         final long sleepMillis = sleepDuration.toMillis();
         sleepPlus1(sleepDuration);
         final long testSuspendMillis = System.currentTimeMillis();
-        final long testSuspendNanos = System.nanoTime();
         watch.suspend();
+        // Capture after suspend so the test interval encloses the watch interval.
+        final long testSuspendNanos = System.nanoTime();
         final long testSuspendTimeNanos = testSuspendNanos - testStartNanos;
         // See sleepPlus1
         final Duration testSuspendDuration = Duration.ofNanos(testSuspendTimeNanos).plusMillis(1);
```

Files: [`stopwatch.repro.diff`](bench/results/multilang/diffs/stopwatch.repro.diff), [`stopwatch.fix.diff`](bench/results/multilang/diffs/stopwatch.fix.diff), full report [`stopwatch_claude.md`](bench/results/multilang/stopwatch_claude.md).
</details>

<details><summary><b>JavaScript (mocha)</b>: expressjs/session · `.originalMaxAge should equal original maxAge` (upstream [5d5b51f](https://github.com/expressjs/session/commit/5d5b51ff220f0e0d2adca06b3fbffc3310e56975))</summary>

**Reproducer** (20/20 failed, signature 1.00 vs CI):

```diff
diff --git a/test/session.js b/test/session.js
index c0f1716..ed7f0ea 100644
--- a/test/session.js
+++ b/test/session.js
@@ -1896,7 +1896,11 @@ describe('session()', function(){
 
       describe('.originalMaxAge', function () {
         it('should equal original maxAge', function (done) {
+          var _realNow = Date.now // heisenhound-repro
+          var _fakeT = _realNow() // heisenhound-repro
+          Date.now = function () { return _fakeT++ } // heisenhound-repro
           var server = createServer({ cookie: { maxAge: 2000 } }, function (req, res) {
+            Date.now = _realNow // heisenhound-repro
             res.end(JSON.stringify(req.session.cookie.originalMaxAge))
           })
```

**Fix** (0/20 failed with the reproducer, 0/20 failed without):

```diff
diff --git a/session/cookie.js b/session/cookie.js
index a8b4e57..f006729 100644
--- a/session/cookie.js
+++ b/session/cookie.js
@@ -92,6 +92,12 @@ Cookie.prototype = {
     this.expires = typeof ms === 'number'
       ? new Date(Date.now() + ms)
       : ms;
+
+    // record the requested max-age exactly, rather than re-deriving it from
+    // `expires - Date.now()`, which drifts if the clock ticks in between
+    if (typeof ms === 'number') {
+      this.originalMaxAge = ms
+    }
   },
 
   /**
```

Files: [`express_session.repro.diff`](bench/results/multilang/diffs/express_session.repro.diff), [`express_session.fix.diff`](bench/results/multilang/diffs/express_session.fix.diff), full report [`express_session_claude.md`](bench/results/multilang/express_session_claude.md).
</details>

<details><summary><b>JavaScript (node:test)</b>: pinojs/pino · `transport uses pino config without customizations` (upstream [#2434](https://github.com/pinojs/pino/pull/2434))</summary>

**Reproducer** (20/20 failed, signature 0.00 vs CI):

```diff
diff --git a/test/transport/uses-pino-config.test.js b/test/transport/uses-pino-config.test.js
index 7546812..3ced4eb 100644
--- a/test/transport/uses-pino-config.test.js
+++ b/test/transport/uses-pino-config.test.js
@@ -81,6 +81,14 @@ test('transport uses pino config without customizations', async (t) => {
 
   const error = new Error('qux')
   instance.info('baz')
+  const origError = instance.error.bind(instance) // heisenhound-repro
+  instance.error = (...args) => { // heisenhound-repro
+    watchFileCreated(destination).then(() => { // heisenhound-repro
+      setTimeout(() => { // heisenhound-repro
+        try { origError(...args) } catch (e) {} // heisenhound-repro
+      }, 300) // heisenhound-repro
+    }) // heisenhound-repro
+  } // heisenhound-repro
   instance.error(error)
   await watchFileCreated(destination)
   const result = parseLogs(await readFile(destination))
```

**Fix** (0/20 failed with the reproducer, 0/20 failed without):

```diff
diff --git a/test/transport/uses-pino-config.test.js b/test/transport/uses-pino-config.test.js
index 7546812..62840ab 100644
--- a/test/transport/uses-pino-config.test.js
+++ b/test/transport/uses-pino-config.test.js
@@ -7,7 +7,7 @@ const { join } = require('node:path')
 const { readFile } = require('node:fs').promises
 const writeStream = require('flush-write-stream')
 
-const { watchFileCreated, file } = require('../helper')
+const { watchFileCreated, watchForWrite, file } = require('../helper')
 const pino = require('../../')
 
 const { pid } = process
@@ -84,6 +84,9 @@ test('transport uses pino config without customizations', async (t) => {
   instance.error(error)
   await watchFileCreated(destination)
   const result = parseLogs(await readFile(destination))
+  // the file is non-empty as soon as the first line lands; wait for the error line too
+  await watchForWrite(destination, '"severityText":"error"')
+  result.splice(0, result.length, ...parseLogs(await readFile(destination)))
 
   assert.deepEqual(result, [{
     severityText: 'info',
```

Files: [`pino.repro.diff`](bench/results/multilang/diffs/pino.repro.diff), [`pino.fix.diff`](bench/results/multilang/diffs/pino.fix.diff), full report [`pino_claude.md`](bench/results/multilang/pino_claude.md).
</details>

<details><summary><b>Python (pytest)</b>: tox-dev/filelock · `test_strict_soft_reaper_does_not_retry_sharing_error` (upstream [#809](https://github.com/tox-dev/filelock/pull/809))</summary>

**Reproducer** (30/30 failed, signature 0.99 vs CI):

```diff
diff --git a/tests/test_strict_soft_failures.py b/tests/test_strict_soft_failures.py
index be123ea..384a86f 100644
--- a/tests/test_strict_soft_failures.py
+++ b/tests/test_strict_soft_failures.py
@@ -497,6 +497,7 @@ def test_strict_soft_reaper_does_not_retry_sharing_error(tmp_path: Path, mocker:
     )
 
     started = time.perf_counter()
+    time.sleep(0.15)  # heisenhound-repro
     assert StrictSoftFileLock(lock_path).claims == ()
     elapsed = time.perf_counter() - started
     reaper_unlinks = [call.args[0] for call in unlink.call_args_list].count(private_path)
```

**Fix #1, blocked** (it mocked `time.sleep`, which also silenced the reproducer; all 4 fixes were blocked, so the result is `no_fix`):

```diff
--- a/tests/test_strict_soft_failures.py
+++ b/tests/test_strict_soft_failures.py
@@ -488,7 +488,11 @@ def test_strict_soft_reaper_does_not_retry_sharing_error(tmp_path: Path, mocker:
     _initialize_protocol(lock_path)
     private_path = _private_claim_path(lock_path, "0" * 32)
     private_path.write_bytes(b"abandoned")
     os.utime(private_path, (0, 0))
+    # Any retry backoff or scheduler pause must not turn this into a wall-clock race. Sleeps are stubbed out so
+    # elapsed reflects only the claim scan. The unlink call count below is what proves the reaper did not retry.
+    sleep = mocker.patch.object(time, "sleep")
+    sleep.side_effect = lambda _seconds: None
     unlink = mocker.patch.object(
         Path,
         "unlink",
```

Files: [`filelock.repro.diff`](bench/results/multilang/diffs/filelock.repro.diff), [`filelock.fix.diff`](bench/results/multilang/diffs/filelock.fix.diff), full report [`filelock_claude.md`](bench/results/multilang/filelock_claude.md).
</details>
<!-- multilang-code:end -->

Caveats: one run each; pino's CI log is the issue's text (no exception type, so the CI-match check did not run);
commons-lang's log is a loaded local run; commons-collections' log is a local failure (the fix commit links no CI run). The cheat rules for each language are tested in `tests/test_langs.py`, and
JavaScript and Java toy repos run the whole agent end to end offline (`tests/test_agent_js.py`, `tests/test_agent_java.py`).

## 9c. Faster runs: stop early, run in parallel

A batch now stops once its verdict cannot change (a fix's first failure, a reproducer that already passed too often);
accepting still needs every run. `--workers N` runs the repetitions in parallel. Same verdicts in every mode; the full
agent loop on the real dask `test_failed_worker` went from 152 s to 121 s (stop early) and 55 s (plus 4 workers);
the real Java commons-collections case from 415 s to 260 s with 4 workers.
Details, caveats (parallel load changes timing): [docs/SPEED.md](docs/SPEED.md).

## 10. Tests

```bash
python -m pytest -q -m "not live"   # 270 passed, 2 skipped, 1 deselected; offline, no network (about 4-6 minutes)
python -m pytest -q -m live         # opt-in: talks to real SIE / LLM endpoints
```

- **Unit tests** for log parsing, the anti-cheat policy, the command policy, patching, signatures, the SIE
  layer, history mining and the benchmark.
- **Language adapters** (`tests/test_langs.py`): mocha / jest / node:test / surefire / JUnit-console parsing and
  run counting, and the JavaScript and Java cheat rules. Toy repos in both languages run the agent end to end with real
  `node` / `javac` + JVM runs: `tests/toy_repo_js` (`tests/test_agent_js.py`) and `tests/toy_repo_java`
  (`tests/test_agent_java.py`, skipped without a JDK and the JUnit console jar; set `HH_JUNIT_CONSOLE_JAR`).
- **End-to-end tests** on a toy repo with a seeded flaky test (`tests/toy_repo`) and a hanging test with a
  child process (`tests/toy_repo_hang`): happy path, cheat blocked then real fix, not flaky, no repro,
  wrong signature caught, human rejects, dirty repo refused, **an LLM failure ends as `error`, not
  `no_repro`**, **the SIE reviewer blocks a cheat the regex allows**, and **secrets in the CI log never reach
  the LLM**.
- Every new safety rule ships with a test that reproduces the cheat it blocks.
- Some runner tests start real `pytest` subprocesses (marked `slow`), so the full run takes a few minutes.

---

## 11. Quickstart

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q
cp .env.example .env                                      # CLAUDE_API_KEY, SIE, target repo
```

**SIE**: Serverless (`SIE_API_KEY` from [console.superlinked.com](https://console.superlinked.com), set
`SIE_BASE_URL=https://api.superlinked.com`) or self-hosted:

```bash
docker run -d --name sie -p 8090:8080 ghcr.io/superlinked/sie-server:latest-cpu-default
echo "SIE_BASE_URL=http://localhost:8090" >> .env
python scripts/sie_smoke.py           # lists models, runs extract / classify / encode / score
```

**Target repo** (dask/distributed):

```bash
git clone https://github.com/dask/distributed ../distributed
cd ../distributed && python -m venv .venv
.venv/bin/pip install -e . pytest pytest-repeat pytest-timeout pytest-rerunfailures pytest-cov numpy
git config core.autocrlf false        # Windows: keep LF so patches apply
```

```bash
heisenhound index                                       # mine + embed past flaky fixes (once, ~1 min)
heisenhound triage ci.log                               # facts, cause, similar past fixes
heisenhound run ci.log --test <nodeid> --runs 30        # full loop; asks you before committing
heisenhound run ci.log --no-sie                         # baseline without SIE
heisenhound run ci.log --replay repro.diff --replay fix.diff   # replay diffs, no LLM needed
heisenhound check-patch some.diff                       # what would the anti-cheat policy say?
heisenhound check-patch --fix --sie some.diff           # ... and the SIE reviewer?
heisenhound redact ci.log                               # what gets masked before the LLM sees the log
heisenhound check-cmd "git push origin main"            # what would the command policy say?
heisenhound bench bench/cases.yaml --mode triage        # the measured numbers
python scripts/make_readme_images.py --upstream-repo ../distributed   # regenerate these images
```

Run statuses: `approved`, `rejected` (human said no), `not_flaky`, `no_repro`, `no_fix`, and `error`
(something broke, such as the LLM connection; says nothing about the bug).

On Windows, if launching `heisenhound.exe` is blocked by policy, `python -m heisenhound.cli …` is the same.

## 12. What we add over the closest existing thing

dask/distributed ships an AI skill, `.agents/skills/shakedown-flaky-test/SKILL.md` (PR #9319): a prompt-only
recipe (reproduce with `--count`, fix, verify, don't open PRs). Heisenhound adds:

1. **CI-vs-local failure matching** with SIE. The skill leaves "is this even the same bug?" to a human.
2. **Memory** of the repo's own past flaky fixes, and cause classification.
3. **A deterministic reproducer.** The fix must pass **with the reproducer still applied**. Brute-force
   `--count` saw 0–4 failures in 20–30 runs; the reproducers made it 100%.
4. **Measurement.** Every claim above comes with a committed report.
5. **Safety in code, not in a prompt**, and a human gate before any commit.
6. **SIE guardrails around the LLM**: secrets masked before the log leaves the machine, and a second
   reviewer that catches cheats no rule anticipated.

**We tested this head to head (one case).** Claude Opus 5.5 with dask's own skill as its only instructions
(`scripts/prompt_only_agent.py`), on `test_failed_worker` at the pre-fix commit, with the same CI log. It changed
`distributed/actor.py`, verified 3,750 green runs, and reported "fixed" ($0.31, 12 turns). Both fixes were then
judged the same way, by code ([bench/results/prompt_only/SUMMARY.md](bench/results/prompt_only/SUMMARY.md)):

| check | Claude + dask's skill | Heisenhound |
|---|---|---|
| fix alone, 30 runs | 0 / 30 failed | 0 / 30 failed |
| fix with the "worker lost" message forced 3 s late, 30 runs | **30 / 30 failed** (CI's `OSError`) | **0 / 30 failed** |
| the maintainers' own race test from their fix (`test_failed_worker_before_future_update`), 30 runs | **30 / 30 failed** | **0 / 30 failed** |

![Claude + dask's skill vs Heisenhound, judged by code](docs/img/prompt-only-vs-heisenhound.png)

Many green runs are not proof for a flaky test: the prompt-only fix made the race rarer on this laptop but did not
remove it. One case, one run per side, so this shows behaviour, not a rate. Reproduce:
`scripts/prompt_only_agent.py`, then `scripts/judge_fix.py` and `scripts/judge_upstream_test.py`
(`python scripts/show_comparison.py` prints the table).

## 13. Honest limitations

- One machine: flakiness depends on load and hardware (one test flaked 0/30 one hour, 5–9/30 the next).
- The agent runs LLM-written code locally; a product needs containers.
- Policy checks are pattern-based. They caught every cheat we saw, but they are not a proof.
- Older history needs older dependencies; end-to-end cases are 2025–2026 commits or current `main`.
- JavaScript: two real cases, Java: one (§9b); Go, Rust and others have no adapter yet.
- With a strong model, SIE did not change the end-to-end success rate or cost (see §9). Its measured value
  is in the guardrails and cheap inference (§5).
- We wrote the red-team cheats ourselves, so 16/16 shows coverage of known cheat families, not a rate on new
  model behaviour. The reviewer wrongly flagged 1 of 32 verified honest fixes (a busy-wait). That costs one
  attempt, not a bad commit.
- Masking is best-effort: 4 of 78 planted secrets got through (unusual key formats).
- The Serverless end-to-end run is a single case, to show the stack works on the merged code. The 12/12
  with/without-SIE evidence was collected before the merge and on self-hosted SIE.

## 14. Repo layout

```
heisenhound/   config · logparse · sie_layer · history · runner · signature · policy · guard · patcher
               codectx · llm · agent · report · bench · cli · gitutil · langs (JS / Java adapters)
scripts/       sie_smoke · mine_cases · fetch_failures · scout_repro · scout_open_issues
               build_cases · make_readme_images · sie_ab* · exp_guardrail · exp_redact · exp_retrieval
bench/guardrail/   16 red-team cheat patches (redteam.py) + demo diffs and a CI log with planted secrets
bench/results_experiments/   with-vs-without-SIE experiments: guardrail, redaction, SIE-hosted triage, BM25 retrieval
bench/         cases.yaml (59 hand-labelled cases) · logs/ · real/ (open issues) · replay/
               results/ (self-hosted CPU run, runs/, sie_ab/, safety/, approval/)
               results_serverless/ (SIE Serverless re-run on the merged code) · results/serverless_e2e/
docs/img/      every image above, generated from committed evidence
tests/         unit + end-to-end tests (toy repo with a seeded flaky test), all offline
```

For contributors and AI agents: start with **[AGENTS.md](AGENTS.md)**. The original plan is in
[BUILD_PLAN.md](BUILD_PLAN.md); the demo script is in [DEMO.md](DEMO.md); the team progress note is
[docs/PROGRESS_UPDATE.md](docs/PROGRESS_UPDATE.md).
