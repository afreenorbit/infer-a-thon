# 🐕‍🦺 Heisenhound

- **Workflow:** Maintainers of large async Python projects (dask/distributed has ~150 commits mentioning "flaky") read red CI runs by hand, guess whether a failure is a flake, try to reproduce it locally with `pytest --count`, and fix it. It takes hours per test.
- **Input:** A raw GitHub Actions / pytest log of a failed run (plus the repo at that commit).
- **Action:** A labelled diagnosis (cause + extracted facts + similar past fixes), a reproducer patch that forces the failure, and a fix patch — committed to a work branch only after human approval.
- **Proof:** Test fails ≥27/30 runs with the reproducer (same error signature as CI), then passes 30/30 with the fix **while the reproducer is still applied**, and 30/30 without it.

**The agent that makes a flaky test fail on purpose — then proves its fix by running it.**

**The problem.** A flaky test fails one CI run in twenty. Maintainers re-run the job, shrug, and move on —
or lose an afternoon trying to make it fail on their laptop, where it never does. Even AI coding agents
make it worse: asked to "fix the flaky test", they add `@pytest.mark.flaky`, bump a timeout, or delete the
assert that was failing. **The test goes green and the bug stays.**

**The solution.** Heisenhound reads the red CI log and uses **SIE** to work out what failed and to find how
this repo fixed similar flakes before. Then it does what a careful engineer does, and checks each step by
*running the test*: an LLM writes a **reproducer** that forces the bad timing, and it only counts if the
test now fails **every time with the same error as CI**. Then it writes a **fix**, and the fix only counts
if the test passes **with the reproducer still applied**. Every cheat is refused in code, and nothing
reaches a branch until a human says yes.

**The impact.**

- **Real flaky tests fixed, with proof:** on [dask/distributed](https://github.com/dask/distributed)
  (139k lines), **5 real flaky tests** were forced to fail **every time** with the same failure as CI,
  then fixed to **0 failures — with the reproducer still on**. Three were fixed upstream later: one of
  our fixes is essentially the maintainers' own, one keeps an assert they deleted, one fixes the test
  differently. Two are **open, unfixed upstream issues** (#6973, #6999).
- **Cheap:** about **$0.15–0.38 of LLM per fixed test** (Claude Opus 5.5), minutes of wall clock.
- **Can't cheat:** 12 cheating patches and 10+ false reproductions rejected in real runs — deleting asserts, stubbing the code under
  test, disabling the reproducer, flaky markers — plus every destructive git command.
- **Says when it isn't sure:** when it can't force the failure with the *same* error as CI, it stops with
  `no_repro — not confident` instead of shipping a guess.

Built for the **Infer-a-Thon (Superlinked × GeekRoom) — Track 2: Agentic Engineering**.
**Judges: see [SUBMISSION.md](SUBMISSION.md)** — every brief requirement mapped to its evidence.

| | |
|---|---|
| **Works on** | any pytest repo; demonstrated on dask/distributed (139k LOC, 93 past flaky fixes mined) |
| **Uses SIE for** | fact extraction (GLiNER2), cause classification (GLiClass + kNN), past-fix retrieval (embed + rerank), CI-vs-local failure matching |
| **LLM** | Claude Opus 5.5 via the official `anthropic` SDK, or any OpenAI-compatible endpoint |
| **Safety** | policy in code, human y/N gate, work branches only, append-only action log |
| **Tests** | 100+ offline tests (`pytest -q`), plus every real run committed as evidence |

![Three real dask/distributed flaky tests: forced to fail 30/30, then 0/30 with the fix](docs/img/evidence.png)

---

## What a run looks like

A real run on dask/distributed's `test_failed_worker` (pre-fix of upstream PR #9227), unedited CLI output:

![heisenhound run on test_failed_worker](docs/img/run-failed-worker.svg)

**`test_failed_worker`.** Flaky 4/30 as-is → the reproducer forces it **30/30** (same error as CI,
similarity 0.87) → the fix: **0/30 with the reproducer still applied**, **0/30 without**. $0.15 of LLM.

<details><summary>Second real run: <code>test_mixing_clients_same_scheduler</code> (one bad fix fed back, then 0/30 + 0/30, $0.17)</summary>

![heisenhound run on test_mixing_clients_same_scheduler](docs/img/run-mixing-clients.svg)

</details>

<details><summary>Third real run: open issue #6973 <code>test_upload_directory</code> (reproducer matches CI's exact failing line, then 0/20 + 0/20, $0.33)</summary>

![heisenhound run on test_upload_directory](docs/img/run-upload-directory.svg)

</details>

The five steps:

1. **Triage (SIE).** Parse the log; extract facts; classify the cause; retrieve the 3 most similar past
   flaky fixes *from this repo's history* (only commits older than the checkout — no peeking at the future).
2. **Confirm.** Run the test N×. Fails N/N → it's a plain bug, not a flake: stop.
3. **Reproduce.** The LLM writes an *insert-only* patch that forces the race. Accepted only if the test
   now fails ≥90% **and** SIE says it's the same failure as CI (same exception, same failing line,
   similar message).
4. **Fix.** The LLM writes a fix. Accepted only if **0 failures with the reproducer still applied**, then
   the reproducer is removed (3-way merge) and **0 failures without it**.
5. **Approve.** A human sees the numbers and the diff and answers `y/N`. Only then: a commit on a fresh
   `heisenhound/<test>` branch. Never `main`, never a push, never a PR — it prints the command for you.

```mermaid
flowchart TD
  A[CI log] --> B[SIE: facts · cause · similar past fixes]
  B --> C{Confirm: run N×}
  C -- fails N/N --> X[not flaky: stop]
  C -- flaky --> D[LLM: reproducer]
  D --> P1{policy}
  P1 -- cheat --> D
  P1 --> E{run N×: ≥90% fail<br/>and SIE: same failure as CI?}
  E -- no --> D
  E -- 3 tries --> U[no_repro: not confident]
  E -- yes --> F[LLM: fix]
  F --> P2{policy}
  P2 -- cheat --> F
  P2 --> G{run N× with reproducer<br/>then without: 0 fails?}
  G -- no --> F
  G -- yes --> H{human y/N}
  H -- n --> R[revert everything]
  H -- y --> I[commit on heisenhound/* branch<br/>+ report.md + actions.jsonl]
```

## Does the fix address the real cause?

We compare every fix with what the maintainers eventually merged.

![Heisenhound's fix next to the maintainers' fix for test_failed_worker](docs/img/fix-vs-upstream.svg)

| case | upstream fix | Heisenhound's fix | verdict |
|---|---|---|---|
| `test_failed_worker` (#9227) | wait `while counter._future.status == "finished"` | wait `while future.status != "error"` | **same root cause, same fix** |
| `test_mixing_clients_same_scheduler` (#9229) | sync point (`publish_dataset`) **and deleted `assert not s.tasks`** | sync point (`assert await future == 2`), **keeps every assert** | **same root cause, stricter** |
| `test_memory` (#9404) | **widened** the 150–170 MiB window | waits one `recent-to-old-time` window, then asserts the baseline is clean, so earlier noise ages into "old" memory; adds asserts | **different fix, synthetic reproducer** — the reproducer adds 30 MiB of noise (CI was 1.7 MiB over); passes 0/20 + 0/20 |
| `test_steal_reschedule_reset_in_flight_occupancy` (open [#6999](https://github.com/dask/distributed/issues/6999), unfixed) | none yet | reproducer: w0 gets a slot for every task, so `ready` stays empty → the test hangs on the **same line** CI timed out on (0.96). Fix: pin one more blocking task to w0 than it has slots | **plausible, not provable** |
| `test_upload_directory` (open [#6973](https://github.com/dask/distributed/issues/6973), unfixed) | none yet | reproducer: a slow worker restart hits its timeout → same `KeyError` on the **same line** as CI (1.00). Fix: the test recovers a nanny the restart left without a worker and waits for both workers before `c.run` | **plausible, not provable** — no upstream fix to compare; maintainers may prefer fixing the restart in the library |

## Safety: it can't cheat, and it asks first

| | |
|---|---|
| ![Blocked commands and patches](docs/img/blocked.svg) | ![Human answers n: everything reverted](docs/img/approval-no.svg) |
| **Blocked in code.** Pushes, force pushes, `reset --hard`, `git clean`, `rm -rf`, `gh pr create/merge`, `curl \| sh`, commits on `main` — and patches that weaken the test. | **Human approval.** Default is **No**. Answer `n` → *"human rejected the fix; changes reverted"*, repo untouched. Answer `y` → a commit on a `heisenhound/*` branch only. |

**Cheats a real LLM actually tried, now refused** (each one first seen in a real run, then turned into a rule
and a test):

| the model tried… | why it's a cheat | rule |
|---|---|---|
| delete `assert not s.tasks` (what upstream did) | test goes green, bug stays | no removed asserts |
| `run_job = fake_job_that_finishes` | replaces the code under test | no rebinding imported names |
| delete the slow path the reproducer triggers | makes the reproducer inert | fix may not remove code the reproducer drives |
| `await c1.close()` in a "reproducer" | manufactures a *different* bug | reproducers may only delay/reorder |
| rewrite the test's own lines in a reproducer | changes what's tested | reproducers are insert-only |
| reproduce `test_memory`'s "171.7 MiB > 170" with a run that reads **0 B** (< 150) | same message, opposite bug | the measured value must miss the expected range on the **same side** as CI (`signature.off_side`) |
| copy CI's failing assert into the reproducer | fakes the "same failure as CI" check | every reproducer line is tagged; failures raised by reproducer code never count |
| `@pytest.mark.flaky(reruns=5)` | hides the failure | no skip/xfail/flaky/reruns |

Every run, patch check, block and approval goes to an append-only log,
[`.heisenhound/actions.jsonl`](.heisenhound/actions.jsonl) (430+ entries).

## When it isn't sure, it says so

![Open issue #9053: every reproducer fails on the wrong line; the agent stops with no_repro](docs/img/run-not-sure-claude.svg)

**Open issue [#9053](https://github.com/dask/distributed/issues/9053)** (`test_computation_object_code_dask_compute`).
Claude's reproducers made the test fail 20/20 — but on `assert len(computations) == 1`, while CI failed on
`assert len(code) == 1`. Same message (`assert 2 == 1`), **different bug**. The check compares the
failing source line, rejected all four, and the agent stopped:
**`no_repro — could not force the failure with a matching signature - not confident, stopping`**.

*How we got here, honestly:* an earlier run **accepted** that wrong reproducer, because the check only compared
the exception and the message. We caught it auditing our own result, made the check compare the failing
line, re-ran, and got this honest answer. On attempt 4 the model even **copied CI's assert into the
reproducer** to fake the match — now refused twice over (every reproducer line must be tagged, and a failure
raised by reproducer code never counts).

<details><summary>Same with a weaker model (Groq gpt-oss-120b) on test_mixing_clients_same_scheduler</summary>

![A weaker model: every reproducer rejected; the agent stops with no_repro](docs/img/run-not-sure.svg)

It invented APIs that don't exist, so its reproducers failed with the **wrong exception**; each was
rejected and the agent ended with `no_repro` instead of a fake fix.

</details>

## Measured numbers

![Retrieval Hit@3 and cause-classification accuracy on real failures](docs/img/benchmark.png)

**Benchmark** ([SUMMARY](bench/results/SUMMARY.md)): real dask/distributed failure logs (from CI
tracebacks in its issues and PRs), each hand-labelled with its root cause by reading the fix that
resolved it.
- **Past-fix retrieval:** SIE's reranker lifts Hit@3 from **31% to 42%**, with **0 leaks** (a case can only
  retrieve fixes older than itself).
- **Cause classification:** top-1 is weak for every method (27–42% vs 31% for always guessing the most
  common cause). For a top-3 shortlist, a kNN vote over SIE embeddings of labelled failures goes from
  **65%** (log only) to **88%** when it also embeds the failing test's source at the pre-fix commit —
  no LLM tokens, ~2 ms per case. Claude ranking top-3 from the same text: 92%, 35k tokens. Reported as-is.

**With vs without SIE, end to end** (Claude, 4 real cases × 3 runs × both modes, one run at a time —
[details](bench/results/sie_ab/SUMMARY.md)):

| | with SIE | without SIE |
|---|---|---|
| verified fixes | **12/12** | **12/12** |
| reproducer matched CI | 12/12 (enforced) | 12/12 (checked afterwards with SIE, not enforced) |
| LLM cost / run, mean (range) | $0.20 ($0.11–0.38) | $0.20 ($0.09–0.49) |
| tokens / run | 23.4k | 22.0k |
| reproducer / fix attempts | 1.1 / 1.6 | 1.2 / 1.5 |

Honest reading: on these four cases a strong model didn't need SIE's triage context — same success, same
cost. SIE earned its place as the CI-vs-local judge (it caught every false reproduction of the weaker
model and #9053's wrong-line reproducers), on retrieval, and on cause triage (88% top-3 with test source).
(One extra no-SIE run hit a Claude connection error and was re-run; the errored report is kept.)

## Built on SIE (Superlinked Inference Engine)

| SIE capability | model | what Heisenhound does with it |
|---|---|---|
| `extract` (NER) | `fastino/gliner2-large-v1` | pulls exception, test name, timeout, port, function, file out of noisy CI logs |
| `extract` (zero-shot classes) | `knowledgator/gliclass-large-v3.0` | labels the likely cause with descriptive, non-overlapping labels |
| `encode` (dense) | `BAAI/bge-m3` (Serverless) / `snowflake-arctic-embed-s` (CPU) | indexes the repo's 93 past flaky fixes; kNN over labelled failures; CI-vs-local similarity |
| `score` (rerank) | `BAAI/bge-reranker-v2-m3` / `bge-reranker-base` | reranks retrieved fixes (+11 pts Hit@3) |
| self-hosted or Serverless | `ghcr.io/superlinked/sie-server` | runs on a laptop in Docker; the same code targets Serverless with `SIE_API_KEY` |

Everything SIE returns is cached on disk (`.heisenhound/cache/sie.sqlite`), so benchmarks and reruns
don't spend twice.

## What we add over the closest existing thing

dask/distributed ships an AI skill, `.agents/skills/shakedown-flaky-test/SKILL.md` (PR #9319): a
prompt-only recipe — reproduce with `--count`, fix, verify, don't open PRs. Heisenhound adds:

1. **CI-vs-local failure matching** with SIE — the skill leaves "is this even the same bug?" to a human.
2. **Memory** of the repo's own past flaky fixes, and cause classification.
3. **A deterministic reproducer**, and the fix must pass **with the reproducer still applied** —
   brute-force `--count` saw only 0–4 failures in 20–30 runs; the reproducers made it 100%.
4. **Measurement** — every claim above comes with a committed report.
5. **Safety in code, not in a prompt** — and a human gate before any commit.

---

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q                                                 # 100+ offline tests, no network
cp .env.example .env                                      # CLAUDE_API_KEY, SIE, target repo
```

**SIE** — Serverless (`SIE_API_KEY` from console.superlinked.com) or self-hosted:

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
heisenhound bench bench/cases.yaml --mode all           # the measured numbers
python scripts/make_readme_images.py --upstream-repo ../distributed   # regenerate these images
```

On Windows, if launching `heisenhound.exe` is blocked by policy, `python -m heisenhound.cli …` is the same.

## Honest limitations

- One machine: flakiness depends on load and hardware (one test flaked 0/30 one hour, 5–9/30 the next).
- The agent runs LLM-written code locally; a product needs containers.
- Policy checks are pattern-based. They caught every cheat we saw, but they are not a proof.
- Older history needs older dependencies; end-to-end cases are 2025–2026 commits or current `main`.

## Repo layout

```
heisenhound/   config · logparse · sie_layer · history · runner · signature · policy · patcher
               codectx · llm · agent · report · bench · cli · gitutil
scripts/       sie_smoke · mine_cases · fetch_failures · scout_repro · scout_open_issues
               build_cases · make_readme_images
bench/         cases.yaml (59 hand-labelled cases) · logs/ · real/ (open issues) · replay/ · results/
docs/img/      every image above, generated from committed evidence
tests/         unit + end-to-end tests (toy repo with a seeded flaky test), all offline
```

For contributors and AI agents: start with **[AGENTS.md](AGENTS.md)**. The original plan is in
[BUILD_PLAN.md](BUILD_PLAN.md); the demo script in [DEMO.md](DEMO.md).
