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
[`bench/README.md`](bench/README.md) for how the dataset was built.

### Real case: `test_mixing_clients_same_scheduler` (dask/distributed, flaky until PR #9229)

Pre-fix commit, Windows laptop, 30 runs per step ([full report](bench/results/runs/mixing_clients_replay.md)):

| step | result |
|---|---|
| baseline (as-is) | 0/30 failed — brute-force `--count` alone would never find it here |
| with reproducer (`c1.scheduler_comm.interval = 0.5`) | **30/30 failed**, signature vs CI **0.98 ✅** |
| fix #1 — delete `assert not s.tasks` (what the upstream PR did) | **🛑 blocked by policy: removes 1 assert** |
| fix #2 **with** reproducer still applied | **0/30 failed** |
| fix #2 without reproducer | **0/30 failed** |
| committed | `heisenhound/test_mixing_clients_same_scheduler` (fix only, reproducer stripped) |

This run used `--replay` (hand-written diffs fed through the exact same pipeline) because no LLM key was
configured yet; the agent, policy, runner and verification are identical in LLM mode. A first replayed
fix that *looked* right was **rejected by the agent** (still 30/30 failing with the reproducer); the
evidence gate works on humans too.

*More numbers in [`bench/results/SUMMARY.md`](bench/results/SUMMARY.md) as benchmark runs complete.*

---

## Repo layout

```
heisenhound/   config · logparse · sie_layer · history · runner · signature · policy · patcher
               codectx · llm · agent · report · bench · cli · gitutil
scripts/       sie_smoke · mine_cases · fetch_failures · scout_repro · build_cases
bench/         cases.yaml (59 hand-labelled dask/distributed cases) · logs/ · replay/ · results/
tests/         unit + end-to-end tests (toy repo with a seeded flaky test), all offline
```

For contributors and AI agents: start with **[AGENTS.md](AGENTS.md)**. The original plan is in
[BUILD_PLAN.md](BUILD_PLAN.md).
