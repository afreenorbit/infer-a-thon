# Heisenhound — Build Plan

> Originally drafted under the working name **FlakeHound**; the project was renamed **Heisenhound**
> (it hunts *Heisenbugs*). Package, CLI, branch prefix (`heisenhound/`) and repro tag
> (`# heisenhound-repro`) follow the new name. Everything else below is the original plan.

**Infer-a-Thon (Superlinked × GeekRoom) · Track 2: Agentic Engineering · Submission deadline: Dec 7**

> An agent that reads a failed CI log, uses SIE to work out *why* a test is flaky, writes a reproducer that makes it fail **every** time, then fixes it — and proves the fix with numbers. Nothing is committed until a human approves.

---

## 0. README header (required by the brief)

- **Workflow:** Maintainers of large async Python projects (dask/distributed has ~150 commits mentioning "flaky") read red CI runs by hand, guess whether a failure is a flake, try to reproduce it locally with `pytest --count`, and fix it. It takes hours per test.
- **Input:** A raw GitHub Actions / pytest log of a failed run (plus the repo at that commit).
- **Action:** A labelled diagnosis (cause + extracted facts + similar past fixes), a reproducer patch that forces the failure, and a fix patch — committed to a work branch only after human approval.
- **Proof:** Test fails ≥27/30 runs with the reproducer (same error signature as CI), then passes 30/30 with the fix **while the reproducer is still applied**, and 30/30 without it.

---

## 1. Verified facts this plan relies on (checked Dec 1)

### Target repo: `dask/distributed`
- ~139k lines of Python, 151 test files → meets the "50,000+ lines" rule.
- `git log -i --grep=flak` returns **148 commits** → the "past fixes" corpus.
- **13 merged flaky-fix PRs in 2026 alone**, e.g. #9405, #9404, #9327, #9326, #9317, #9316, #9313, #9288, #9277, #9229, #9227.
- Install works with plain pip: `pip install -e . pytest pytest-repeat pytest-timeout pytest-rerunfailures`.
- Many tests are marked slow → **must pass `--runslow`** or they skip silently.
- `pytest-repeat` works: `pytest distributed/tests/test_steal.py::test_steal_twice --runslow --count 5`.
- Flakes are **environment dependent**: the pre-fix version of `test_steal_twice` (#9288 says it "was almost always failing on high-CPU-count desktops") passed 10/10 on a 2-core machine. → scout which cases reproduce on *your* machine.
- Repo has `.github/workflows/torture-test.yaml` (inputs: `runs`, `pixi-task`, `pixi-args`) — runs a test N times in CI.

### Closest existing thing
- dask/distributed has an AI agent skill: **`.agents/skills/shakedown-flaky-test/SKILL.md`** (PR #9319). Prompt-only recipe: reproduce with `--count`, fix, verify 5 rounds, never open PRs on its own.
- **What we add:**
  1. CI-vs-local failure signature matching, automated with SIE (extraction + embedding similarity).
  2. Cause classification + memory of the repo's own ~148 past fixes (SIE classify / embed / rerank).
  3. A *deterministic reproducer*; the fix must pass *with the reproducer applied*.
  4. Measurement: benchmark with vs without SIE.
  5. Safety enforced in code (blocked patches/commands + action log).

### SIE (Superlinked Inference Engine)
- SDK: `pip install sie-sdk` (v0.11.4). Serverless via `SIE_API_KEY` (console.superlinked.com), or self-host: `docker run -p 8080:8080 ghcr.io/superlinked/sie-server:latest-cpu-default` + `SIE_BASE_URL`.

| Job | Call | Model | Result |
|---|---|---|---|
| Extract facts | `client.extract(model, Item(text=...), labels=[...])` | `fastino/gliner2-large-v1` | `res["entities"]` |
| Classify cause | `client.extract(model, Item(text=...), labels=[descriptions])` | `knowledgator/gliclass-large-v3.0` | `res["classifications"]` |
| Embed | `client.encode(model, [Item(text=...)])` | `BAAI/bge-m3` | `[{"dense": ndarray}]` |
| Rerank | `client.score(model, Item(text=q), [Item(id=..., text=...)])` | `BAAI/bge-reranker-v2-m3` | `res["scores"]` sorted desc |
| (Optional) Guard | `client.extract(...)` | `Qwen/Qwen3Guard-Gen-4B` | safety verdict |

- Zero-shot accuracy drops when labels overlap → use descriptive, distinct labels.

---

## 2. Architecture

```
CI log ──► logparse (regex) ──► SIE extract ──► SIE classify ──► SIE embed+rerank over past fixes
                                                                         │
                                       ┌─────────────────────────────────┘
                                       ▼
                         CONFIRM: run test N× (fails N/N? → "not flaky", stop)
                                       ▼
          ┌──► REPRODUCE: LLM writes forcing patch ─► policy check ─► apply ─► run N×
          │      need ≥90% fail AND SIE signature match with CI   (else revert, feedback, retry ≤3)
          ▼
          FIX: LLM writes fix ─► policy check ─► apply ─► run N× WITH repro (0 fails)
                                                  ─► remove repro ─► run N× (0 fails)
                                       ▼
                    APPROVE (human sees evidence + diff) ─► commit on work branch
                                       ▼
                         report.json + report.md + actions.jsonl
```

Frontier LLM = the brain. SIE = the eyes and memory. Runner + policy = the judge and the guardrails.

---

## 3–4. Phases

| # | Module | Summary | Tests |
|---|---|---|---|
| 0 | setup | keys, fork+clone distributed with full history, `scripts/sie_smoke.py` | smoke prints entities/classes/vector/scores |
| 1 | `logparse.py` | `clean_lines`, `Failure`, `parse_log`, `summarize_counts` | GHA timestamps+ANSI, two failures, `[3-30]` collapse, setup ERROR, counts, real CI log |
| 2 | `sie_layer.py` | `SIEService` protocol, `RealSIE`, `FakeSIE`, `make_sie`; tail-truncate, drop entities <0.4, count calls, batch encode by 32 | fake facts/classify/embed/rerank; live shape tests |
| 3 | `history.py` | `mine_fixes(repo, grep, before)`, `FixIndex.build/search/save/load` (dense top-20 → rerank → top-3) | temp git repo, `before=` excludes later commits, port query → port fix |
| 4 | `runner.py` | `run_repeated` (`--count=N -p no:cacheprovider -rfE --tb=short -q`), `RunStats`, `calibrate_count` | toy repo: always_fails 5/5, always_passes 0/5 |
| 5 | `signature.py` | `compare` (different exception → no; else cosine ≥ threshold), `best_match` | same/different/empty |
| 6 | `policy.py`, `patcher.py` | command allowlist; anti-cheat patch check (skip/xfail/flaky/reruns, deleted tests, removed asserts, >120 lines); `ActionLog` jsonl; work branch, apply/revert | each cheat blocked, normal fix allowed; push main / rm -rf / reset --hard / gh pr create blocked |
| 7 | `llm.py` | OpenAI-compatible client, `ScriptedLLM`, `extract_diff`, SYSTEM/REPRODUCER/FIX prompts | extract_diff, ScriptedLLM order |
| 8 | `agent.py` | TRIAGE→CONFIRM→REPRODUCE(≤3)→FIX(≤3)→APPROVE→Report; statuses `not_flaky/no_repro/no_fix/rejected/approved` | happy path, cheat blocked, not flaky, no repro, rejected, use_sie=False |
| 9 | `cli.py` | `smoke, index, triage, run, bench, report` with rich output | CliRunner on triage |
| 10 | `bench.py` | 10a dataset (cases.yaml), 10b triage accuracy, 10c retrieval Hit@3, 10d end-to-end with vs without SIE | toy cases → SUMMARY |
| 11 | demo | 3 live cases, measured numbers, unsafe action blocked, video | — |

Cause labels (descriptions passed to GLiClass): timing, concurrency, test_order, resource_leak,
network, environment, nondeterminism — see `heisenhound/config.py`.

## 5. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Flake doesn't reproduce locally | Scout; reproducer prompt *forces* the condition; `no_repro` is an honest outcome |
| Runs are slow | `calibrate_count`; N=10 while developing, 30 for final evidence |
| LLM patch doesn't apply | `git apply --recount`; feed error back; line-numbered source in context |
| SIE model missing | `list_models()`; models configurable; self-host fallback |
| Low classifier accuracy | descriptive labels; report honestly; compare vs LLM classification |
| Benchmark leakage | `mine_fixes(before=parent_sha)` |
| SIE credits | disk cache keyed by (model, text hash); index built once |

**Never cut:** verification by runs, the anti-cheat block, the with/without-SIE number.
