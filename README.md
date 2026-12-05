# 🐕‍🦺 Heisenhound

**An AI agent that makes a flaky test fail on purpose, fixes it, and proves the fix by running the test.**

Built for the **Infer-a-Thon (Superlinked × GeekRoom), Track 2: Agentic Engineering**.
Judges: [SUBMISSION.md](SUBMISSION.md) maps every requirement of the brief to its evidence.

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
   similar flakes before.
2. **Make it fail every time.** An LLM writes a small *reproducer* patch that forces the bad timing. It
   only counts if the test now fails ≥ 90% of runs **with the same error as CI**.
3. **Fix it.** The fix only counts if the test passes **with the reproducer still applied**, and again
   with the reproducer removed.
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
| **Can't cheat** | 12 cheating patches and 10+ false reproductions were rejected in real runs. |
| **Says when it isn't sure** | If it can't force CI's exact failure it stops with `no_repro: not confident` instead of shipping a guess. |
| **Tested** | 177 offline tests pass (`pytest -q`), plus every real run committed as evidence. |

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

```mermaid
flowchart TD
  A[CI log + repo] --> B["TRIAGE (SIE): facts · cause · 3 similar past fixes"]
  B --> C{"CONFIRM: run N×"}
  C -- fails N/N --> X[not flaky: stop]
  C -- flaky --> D[LLM writes a reproducer]
  D --> P1{policy check}
  P1 -- cheat --> D
  P1 --> E{"run N×: ≥ 90% fail<br/>and SIE: same failure as CI?"}
  E -- no --> D
  E -- out of tries --> U[no_repro: not confident]
  E -- yes --> F[LLM writes a fix]
  F --> P2{policy check}
  P2 -- cheat --> F
  P2 --> G{"run N× with reproducer,<br/>then without: 0 fails?"}
  G -- no --> F
  G -- yes --> H{human y/N}
  H -- n --> R[revert everything]
  H -- y --> I["commit on heisenhound/* branch<br/>+ report.md + actions.jsonl"]
```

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
  end
  LLM[Claude Opus 5.5 / any OpenAI-compatible LLM]
  subgraph JUDGE[Judges and guardrails]
    RUN[runner.py: pytest × N, kills hung process trees]
    SIG[signature.py: same failure as CI?]
    POL[policy.py: anti-cheat + command allowlist]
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

SIE is the part that *reads and remembers*. One endpoint, four capabilities, all behind a small
interface (`sie_layer.py`) with an offline fake so tests never touch the network.

| SIE call | model | what Heisenhound does with it |
|---|---|---|
| `extract` (NER) | `fastino/gliner2-large-v1` | Pulls exception, test name, file, timeout and function out of a noisy CI log. |
| `extract` (zero-shot classes) | `knowledgator/gliclass-*` | Labels the likely cause: timing, concurrency, resource leak, environment, and so on. |
| `encode` (dense) | `BAAI/bge-m3` | Indexes the repo's **93 past flaky-test fixes**; kNN over labelled failures; similarity between CI's failure and the local one. |
| `score` (rerank) | `Qwen/Qwen3-Reranker-0.6B` (Serverless) or `BAAI/bge-reranker-*` (self-hosted) | Reorders the retrieved past fixes so the most relevant three go to the LLM. |

Where SIE changes what the agent does:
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
(`SIE_API_KEY`). The same code targets both. All SIE results are cached on disk
(`.heisenhound/cache/sie.sqlite`), so reruns don't pay twice.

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

**Which models, and in which runs**

| SIE call | model on **SIE Serverless** (bench, hybrid, Groq A/B, Serverless run, trace) | model on **self-hosted CPU SIE** (the 12-run strong-model A/B, first bench) | default in `config.py` |
|---|---|---|---|
| extract facts | `fastino/gliner2-large-v1` | `fastino/gliner2-large-v1` | same |
| classify cause | `knowledgator/gliclass-instruct-large-v1.0` | `knowledgator/gliclass-large-v3.0` | `gliclass-large-v3.0` |
| encode | `BAAI/bge-m3` (dim 1024) | `Snowflake/snowflake-arctic-embed-s` | `BAAI/bge-m3` |
| score (rerank) | `Qwen/Qwen3-Reranker-0.6B` | `BAAI/bge-reranker-base` | `BAAI/bge-reranker-v2-m3` |

`BAAI/bge-reranker-v2-m3` and `gliclass-large-v3.0` were not hosted on Serverless when we ran, so those two rows use the
nearest hosted model. Every model id can be overridden with `SIE_EXTRACT_MODEL`, `SIE_CLASSIFY_MODEL`,
`SIE_EMBED_MODEL` and `SIE_RERANK_MODEL`. The agent also prints `SIE: RealSIE` and the retrieved past fixes at the top of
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

Every run, patch check, block and approval goes to an append-only log, `.heisenhound/actions.jsonl`.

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
Past-fix retrieval Hit@3: **38% dense → 42% with the SIE reranker**, 0 leaks (a case can only retrieve
fixes older than itself).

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
CI-vs-local check adds is protection against the wrong bug (next section), plus retrieval and cheap cause triage.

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

## 10. Tests

```bash
python -m pytest -q          # 177 passed, offline, no network (about 2.5 minutes)
python -m pytest -q -m live  # opt-in: talks to real SIE / LLM endpoints
```

- **Unit tests** for log parsing, the anti-cheat policy, the command policy, patching, signatures, the SIE
  layer, history mining and the benchmark.
- **End-to-end tests** on a toy repo with a seeded flaky test (`tests/toy_repo`) and a hanging test with a
  child process (`tests/toy_repo_hang`): happy path, cheat blocked then real fix, not flaky, no repro,
  wrong signature caught, human rejects, dirty repo refused, and **an LLM failure ends as `error`, not
  `no_repro`**.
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

## 13. Honest limitations

- One machine: flakiness depends on load and hardware (one test flaked 0/30 one hour, 5–9/30 the next).
- The agent runs LLM-written code locally; a product needs containers.
- Policy checks are pattern-based. They caught every cheat we saw, but they are not a proof.
- Older history needs older dependencies; end-to-end cases are 2025–2026 commits or current `main`.
- With a strong model, SIE did not change the end-to-end success rate or cost (see §9).
- The Serverless end-to-end run is a single case, to show the stack works on the merged code. The 12/12
  with/without-SIE evidence was collected before the merge and on self-hosted SIE.

## 14. Repo layout

```
heisenhound/   config · logparse · sie_layer · history · runner · signature · policy · patcher
               codectx · llm · agent · report · bench · cli · gitutil
scripts/       sie_smoke · mine_cases · fetch_failures · scout_repro · scout_open_issues
               build_cases · make_readme_images · sie_ab*
bench/         cases.yaml (59 hand-labelled cases) · logs/ · real/ (open issues) · replay/
               results/ (self-hosted CPU run, runs/, sie_ab/, safety/, approval/)
               results_serverless/ (SIE Serverless re-run on the merged code) · results/serverless_e2e/
docs/img/      every image above, generated from committed evidence
tests/         unit + end-to-end tests (toy repo with a seeded flaky test), all offline
```

For contributors and AI agents: start with **[AGENTS.md](AGENTS.md)**. The original plan is in
[BUILD_PLAN.md](BUILD_PLAN.md); the demo script is in [DEMO.md](DEMO.md); the team progress note is
[docs/PROGRESS_UPDATE.md](docs/PROGRESS_UPDATE.md).
