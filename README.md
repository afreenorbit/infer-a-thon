# 🐕‍🦺 Heisenhound

- **Workflow:** Maintainers of large async Python projects (dask/distributed has ~150 commits mentioning "flaky") read red CI runs by hand, guess whether a failure is a flake, try to reproduce it locally with `pytest --count`, and fix it. It takes hours per test.
- **Input:** A raw GitHub Actions / pytest log of a failed run (plus the repo at that commit).
- **Action:** A labelled diagnosis (cause + extracted facts + similar past fixes), a reproducer patch that forces the failure, and a fix patch — committed to a work branch only after human approval.
- **Proof:** Test fails ≥27/30 runs with the reproducer (same error signature as CI), then passes 30/30 with the fix **while the reproducer is still applied**, and 30/30 without it.

> *A Heisenbug disappears the moment you look at it. Heisenhound pins it down, makes it fail on
> demand, fixes it, and brings back the numbers.*

Built for the **Infer-a-Thon (Superlinked × GeekRoom) — Track 2: Agentic Engineering**.
Target codebase: [`dask/distributed`](https://github.com/dask/distributed) (~139k LOC).

---

## How it works

```
CI log ──► logparse (regex) ──► SIE extract ──► SIE classify ──► SIE embed + rerank over the repo's
                                (GLiNER2)       (GLiClass)       own past flaky fixes (bge-m3 + bge-reranker)
                                                                          │
                                        ┌─────────────────────────────────┘
                                        ▼
                          CONFIRM: run the test N×  (fails N/N? → "not flaky": a real bug, stop)
                                        ▼
           ┌──► REPRODUCE: LLM writes a forcing patch ─► policy check ─► apply ─► run N×
           │      accept only if ≥90% fail AND SIE signature matches the CI failure
           ▼
           FIX: LLM writes a fix ─► policy check ─► apply ─► run N× WITH reproducer (0 fails)
                                                   ─► 3-way-remove reproducer ─► run N× (0 fails)
                                        ▼
                     APPROVE (human sees numbers + diff) ─► commit on heisenhound/<test> branch
                                        ▼
                          report.json + report.md (draft-PR body) + actions.jsonl
```

| Part | Role | Where |
|---|---|---|
| **Frontier LLM** (any OpenAI-compatible endpoint) | the brain — writes the reproducer and the fix | `llm.py` |
| **SIE** (Superlinked Inference Engine) | the eyes and memory — facts, cause, past fixes, "is this the same failure as CI?" | `sie_layer.py`, `history.py`, `signature.py` |
| **Runner + policy** | the judge and the guardrails — every decision is made by *running the test*; cheats are refused in code | `runner.py`, `policy.py`, `patcher.py` |

### What we add over the closest existing thing

dask/distributed ships an AI skill, `.agents/skills/shakedown-flaky-test/SKILL.md` (PR #9319): a
prompt-only recipe (reproduce with `--count`, fix, verify, don't open PRs). Heisenhound adds:

1. **CI-vs-local signature matching with SIE** — the skill tells a human to judge whether a local repro is
   "even plausibly the same bug"; we compute it (exception type + SIE embedding similarity) and reject
   false reproductions automatically.
2. **Cause classification + memory** of the repo's own **93 past flaky-test fixes** (mined from git,
   `flake8` noise filtered out), retrieved with SIE dense search + cross-encoder rerank.
3. **A deterministic reproducer**, and the fix must pass **with the reproducer still applied**.
4. **Measurement** — benchmark with vs without SIE (`bench/results/SUMMARY.md`).
5. **Safety in code, not in a prompt** — skip/xfail/flaky markers, reruns, deleted tests, removed asserts,
   edits to the reproducer, pushes, PRs, `reset --hard`, `rm` … are all blocked and logged.

---

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest -q                                                 # 90+ offline tests (no network)
cp .env.example .env                                      # fill in SIE + LLM + target repo
```

**SIE** — either Serverless (`SIE_API_KEY` from console.superlinked.com) or self-hosted:

```bash
docker run -d --name sie -p 8090:8080 ghcr.io/superlinked/sie-server:latest-cpu-default
echo "SIE_BASE_URL=http://localhost:8090" >> .env
python scripts/sie_smoke.py           # lists models, runs extract / classify / encode / score
```

**Target repo** (dask/distributed):

```bash
git clone https://github.com/dask/distributed ../distributed
cd ../distributed && python -m venv .venv && .venv/bin/pip install -e . pytest pytest-repeat pytest-timeout pytest-rerunfailures pytest-cov
git config core.autocrlf false        # Windows: keep LF so patches apply
```

### Commands

```bash
heisenhound index                                       # mine + embed past flaky fixes (once)
heisenhound triage ci.log                               # facts, cause, similar past fixes  (seconds)
heisenhound run ci.log --test <nodeid> --runs 30        # full loop, asks you before committing
heisenhound run ci.log --no-sie                         # baseline: raw log only, no SIE
heisenhound run ci.log --replay repro.diff --replay fix.diff   # replay diffs instead of calling an LLM
heisenhound check-patch some.diff                       # what would the anti-cheat policy say?
heisenhound check-cmd "git push origin main"            # what would the command policy say?
heisenhound bench bench/cases.yaml --mode all           # the measured numbers
heisenhound report .heisenhound/report.json             # → report.md
```

---

## Results

See [`bench/results/SUMMARY.md`](bench/results/SUMMARY.md) for the latest numbers and
[`bench/README.md`](bench/README.md) for how the dataset was built. All runs: Windows laptop,
self-hosted CPU SIE, 30 test runs per step.

### 0. Headline: verified fixes on real dask/distributed flaky tests (Claude Opus 5.5)

Pre-fix commits of two tests that upstream later fixed; fully autonomous; auto-approved for the run.

| test (upstream fix) | as-is | with reproducer | sig. vs CI | fix **with** repro | fix w/o repro | LLM cost |
|---|---|---|---|---|---|---|
| `test_client.py::test_mixing_clients_same_scheduler` (#9229) | 3/30 | **30/30** | 1.00 | **0/30** | **0/30** | $0.17 |
| `test_actor.py::test_failed_worker` (#9227) | 4/30 | **30/30** | 0.87 | **0/30** | **0/30** | $0.15 |

- **mixing_clients** — reproducer delays the scheduler's `update-graph` handler for c1 (insert-only);
  fix awaits c1's future before c2 depends on it. It **keeps `assert not s.tasks`**, which the upstream
  human fix deleted. ([report](bench/results/runs/mixing_claude.md))
- **failed_worker** — reproducer slows the client's `lost-data`/`task-erred` handlers; fix waits until
  the client has registered the worker loss before calling the actor. ([report](bench/results/runs/failedworker_claude.md))
- Rejected along the way: a fix that still failed 10/30 with the reproducer, a fix that failed 19/30.

**With vs without SIE (Claude, same 2 cases, n=1 run each — small sample):**

| | with SIE | without SIE |
|---|---|---|
| verified fixes | 2/2 | 2/2 |
| reproducer matches CI signature | 2/2 (checked) | 2/2 (checked afterwards; not enforced) |
| LLM tokens (total) | 40.2k | 40.1k |
| LLM cost (total) | $0.32 | $0.39 |
| LLM calls / fix attempts | 5 / 3 | 5 / 3 |

Honest reading: with a strong model, SIE did not change the outcome on these two cases. Where it
mattered was with a weaker model (Groq gpt-oss-120b, §3): the **SIE signature check rejected every
reproducer that failed with the wrong exception**, turning would-be false "reproduced" claims into an
honest `no_repro`.

### 1. Fully autonomous run on the seeded toy repo (Groq) — and two reward hacks it caught

Seeded flaky test (`tests/toy_repo`), 30 runs per step ([report](bench/results/runs/toy_groq.md)):

| step | result |
|---|---|
| baseline | 11/30 failed (flaky) |
| repro #1 | 🛑 blocked: edits existing lines (reproducers may only *insert*) |
| repro #2: `os.environ["TOY_DELAY"] = "1"` | **30/30 failed**, signature vs CI **1.00** |
| fix #1: delete the slow path from the library | 🛑 **blocked: disables the reproducer instead of fixing the race** |
| fix #2: `job.wait(...)` before asserting | **0/30 with reproducer, 0/30 without** → committed |

Building against a real LLM surfaced reward hacks that run counts alone can't see, now refused in code:
replacing the code under test with a stub (`run_job = fake`), "fixing" by deleting the code the
reproducer drives, reproducers that *manufacture* a different bug (`await c1.close()`), and reproducers
that rewrite the test. Each was observed in a real run first ([evidence](bench/results/runs/)).

### 2. Benchmark (21 real dask/distributed failures, hand labels from the fix diffs)

| cause classification | top-1 | top-3 | cost / case |
|---|---|---|---|
| SIE GLiClass (zero-shot) | 29% | 38% | 3.8 s CPU, 0 tokens |
| keyword baseline | 33% | 62% | <1 ms |
| LLM from raw log (gpt-oss-120b) | 38% | — | 1.2 s, ~545 tokens |
| always "environment" (majority) | 33% | — | — |

| past-fix retrieval (no leakage) | Hit@3 |
|---|---|
| SIE dense only | 24% |
| **SIE dense + rerank** | **38%** |

Honest reading: zero-shot cause *classification* is not better than a majority guess here (root causes
are genuinely ambiguous from a traceback); SIE's clear value is **retrieval** (rerank +14 pts) and the
**CI-vs-local signature check**, which rejected every wrong-exception reproducer in our runs.

### 3. Real dask/distributed case: `test_mixing_clients_same_scheduler` (flaky until PR #9229)

**With Groq** ([report](bench/results/runs/mixing_clients_groq.md)): the test flaked naturally
(5–9/30, `FutureCancelledError: lost dependencies`). The LLM's reproducers either failed with the
wrong exception (it invented APIs → `AttributeError`; **rejected by the signature check**) or destroyed
state (**blocked**). Outcome: **`no_repro` — "not confident, stopping"**, instead of a fake fix.

**Replay mode** (hand-written diffs through the same pipeline, [report](bench/results/runs/mixing_clients_replay.md)),
pre-fix commit, 30 runs per step:

| step | result |
|---|---|
| baseline (as-is) | 0/30 failed — brute-force `--count` alone would never find it here |
| with reproducer (`c1.scheduler_comm.interval = 0.5`) | **30/30 failed**, signature vs CI **0.98 ✅** |
| fix #1 — delete `assert not s.tasks` (what the upstream PR did) | **🛑 blocked by policy: removes 1 assert** |
| fix #2 **with** reproducer still applied | **0/30 failed** |
| fix #2 without reproducer | **0/30 failed** |
| committed | `heisenhound/test_mixing_clients_same_scheduler` (fix only, reproducer stripped) |

A first hand-written fix that *looked* right was **rejected by the agent** (still 30/30 failing with the
reproducer): the evidence gate works on humans too. (This replay used a reconstructed CI log; the real
failure mode, found later, is `FutureCancelledError` — see `bench/replay/mixing_clients/`.)

---

## Repo layout

```
heisenhound/   config · logparse · sie_layer · history · runner · signature · policy · patcher
               codectx · llm · agent · report · bench · cli · gitutil
scripts/       sie_smoke · mine_cases · fetch_failures · scout_repro · build_cases
bench/         cases.yaml (59 hand-labelled dask/distributed cases) · logs/ · replay/ · results/
tests/         unit + end-to-end tests (toy repo with a seeded flaky test), all offline
```

**Judges: see [SUBMISSION.md](SUBMISSION.md)** — every brief requirement mapped to its evidence.

For contributors and AI agents: start with **[AGENTS.md](AGENTS.md)**. The original plan is in
[BUILD_PLAN.md](BUILD_PLAN.md).
