# AGENTS.md — context for AI coding agents (and humans) working on Heisenhound

Read this first. It is the single source of truth for *what exists, how it fits together,
and what to do next*. Keep it updated when you finish a phase.

## What this project is

**Heisenhound** is an agent for the Infer-a-Thon (Superlinked × GeekRoom), Track 2: Agentic
Engineering. It takes a failed CI log of a **flaky test**, and:

1. **Triage** — parses the log, uses **SIE** (Superlinked Inference Engine) to extract facts,
   classify the flaky cause, and retrieve similar *past flaky fixes* from the repo's own git history.
2. **Confirm** — runs the test N times; if it fails N/N it is a real bug, not a flake → stop.
3. **Reproduce** — an LLM writes a patch that forces the failure; accepted only if the test then
   fails ≥90% of runs **and** the local failure signature matches the CI one (SIE embeddings).
4. **Fix** — LLM writes a fix; accepted only if 0 failures **with the reproducer still applied**
   and 0 failures without it.
5. **Approve** — a human sees the evidence + diff; only then is it committed to a
   `heisenhound/<test>` branch. Never to `main`, never pushed, never a PR automatically.

Target repo for demos/benchmarks: **dask/distributed** (~139k LOC, 148 "flaky" commits).
The full original plan is in [`BUILD_PLAN.md`](BUILD_PLAN.md).

## Golden rules (do not break)

- Everything that talks to SIE or an LLM sits behind a Protocol with an offline fake
  (`FakeSIE`, `ScriptedLLM`). **Default `pytest` must never touch the network.**
  Live tests are `@pytest.mark.live` (run with `pytest -m live`).
- Safety is enforced **in code** (`heisenhound/policy.py`), not in prompts: no skip/xfail/flaky
  markers, no deleting tests or asserts, no pushes to main, no `gh pr create`, etc.
- Never run anything on `main` of the target repo: only `heisenhound/*` or `case/*` branches.
- Small functions, dataclasses, type hints. Dependencies: `sie-sdk numpy httpx pyyaml typer rich`
  (+ `pytest pytest-repeat` for dev). No vector DB — numpy arrays are enough.

## Layout

```
heisenhound/
  config.py     Settings (env/.env), SIE model ids, FACT_LABELS, CAUSE_LABELS
  logparse.py   raw pytest/GHA log -> list[Failure]  (regex only)
  sie_layer.py  SIEService protocol, RealSIE (sie-sdk), FakeSIE (offline), make_sie()
  history.py    mine past flaky fixes from git, FixIndex (embed + rerank)
  runner.py     run `pytest --count N`, parse -> RunStats
  signature.py  does the local failure match the CI failure?
  policy.py     command allowlist, anti-cheat patch checks, ActionLog (jsonl)
  patcher.py    git apply / revert / work branch
  llm.py        OpenAI-compatible client, ScriptedLLM, prompts, extract_diff
  agent.py      the state machine (TRIAGE→CONFIRM→REPRODUCE→FIX→APPROVE)
  bench.py      benchmark harness (with vs without SIE)
  report.py     report.json -> report.md
  cli.py        typer CLI (`heisenhound ...`)
scripts/        sie_smoke.py, mine_cases.py, scout_repro.py, setup_distributed.*
bench/          cases.yaml, logs/, results/   (commit results!)
tests/          unit tests; fixtures/ (CI logs); toy_repo/ (seeded flaky test)
```

## Dev setup

```bash
python -m venv .venv && .venv/Scripts/activate      # (Linux/mac: source .venv/bin/activate)
pip install -e ".[dev]"
pytest -q                                            # offline, must be green
cp .env.example .env                                 # then fill keys
python scripts/sie_smoke.py                          # checks the SIE connection
```

Windows notes (the original dev machine): keep virtualenvs **outside OneDrive** (OneDrive sync
breaks venvs). Self-hosted SIE was run with
`docker run -d --name sie -p 8090:8080 -v sie-hf:/root/.cache/huggingface ghcr.io/superlinked/sie-server:latest-cpu-default`
and `SIE_BASE_URL=http://localhost:8090` (8080 was taken).

## Status (update as you go)

| Phase | What | Status |
|---|---|---|
| 0 | Setup, config, SIE smoke script | done — real self-hosted SIE verified (all 4 models) |
| 1 | `logparse.py` + tests | done — also handles bare traceback fragments from issues |
| 2 | `sie_layer.py` | done — RealSIE has an sqlite disk cache (`.heisenhound/cache/`) |
| 3 | `history.py` | done — 93 real flaky fixes mined from distributed (flake8 noise removed) |
| 4 | `runner.py` + toy repo | done |
| 5 | `signature.py` | done |
| 6 | `policy.py`, `patcher.py` | done — + 3-way reproducer removal, fuzzy patch apply |
| 7 | `llm.py` | done |
| 8 | `agent.py` | done — 8 e2e scenarios on the toy repo |
| 9 | `cli.py` | done — + `--replay` (diff files instead of an LLM), `check-patch`, `check-cmd` |
| 10 | benchmark | done for 10b (triage) + 10c (retrieval) on 21 real logs; 10d e2e pending |
| 11 | demo + submission | 3 cases verified end to end (toy + 2 real distributed); see DEMO.md |

### Lessons learned (read before touching the pipeline)

- **Reverse-applying the reproducer after the fix fails** whenever the fix's hunks are near the repro's
  context. We snapshot file contents instead and remove the repro with a 3-way `git merge-file`
  (`patcher.remove_layer`). Fixes must keep ≥1 unchanged line between their hunks and repro lines.
- **LLM hunk headers are unreliable** → `patcher.apply` falls back to `fuzzy_apply` (content-addressed).
- **Windows**: the distributed clone must be LF (`git config core.autocrlf false`, re-checkout), the CLI
  forces UTF-8 stdout, and pre-2026 distributed commits need `pytest-cov` installed (their `addopts`).
- **Old cases need old dask**: pre-2025 distributed code doesn't import with dask 2026. E2E cases come
  from 2025–2026 (or build a version-matched venv per era).
- Upstream human fixes sometimes **delete asserts or rewrite tests** (e.g. #9229 removed
  `assert not s.tasks`, #9277 rewrote the test) — Heisenhound's policy refuses those, by design.
- **bge-m3 is unusable on the CPU SIE image** (no embeddings in an hour). Use the env overrides
  `SIE_EMBED_MODEL=Snowflake/snowflake-arctic-embed-s` and `SIE_RERANK_MODEL=BAAI/bge-reranker-base`
  (index of 93 fixes builds in ~1 min). Serverless can keep the default bge-m3.
- **Retrieval must be restricted to the checkout's history** (`ancestors(repo, "HEAD")`), otherwise a
  pre-fix checkout retrieves its own future fix. Done in the agent and `triage`.
- **LLM**: `CLAUDE_API_KEY` (preferred; Opus 5.5 via the `anthropic` SDK, effort `CLAUDE_EFFORT`, cost cap `HH_MAX_USD`) or `GROQ_API_KEY` (defaults to `openai/gpt-oss-120b` on Groq's OpenAI endpoint;
  429s honour `retry-after`). Any OpenAI-compatible endpoint works via `LLM_BASE_URL/LLM_API_KEY/LLM_MODEL`.
- **Reward hacks seen with a real LLM, all now blocked in `policy.py` + `agent._apply_llm_patch`:**
  reproducers that edit existing lines (repro must be insert-only), reproducers that destroy state
  (`close/cancel/kill/del/raise`), stubbing the code under test (`run_job = fake` →
  `check_rebinding`), fixes that delete the code the reproducer drives (`check_neutralizes_repro`).
- **LLM grounding**: never show line-number gutters (models copy them); include the source of project
  names the test imports (`codectx.imported_project_source`); on a failed hunk, feed back the real source
  of the referenced functions/classes (`codectx.referenced_source`) and the rejected diff.
- Distributed flakes are load-dependent: `test_mixing_clients_same_scheduler` was 0/30 one hour and
  5–9/30 the next on the same laptop.

### Not done yet / next steps

1. **Done with Claude Opus 5.5** (`CLAUDE_API_KEY` in `.env`, official `anthropic` SDK, `HH_MAX_USD` cap):
   verified fixes on `test_mixing_clients_same_scheduler` and `test_failed_worker` (~$0.16 each, see README).
   Groq gpt-oss-120b could not do the real cases (invents APIs). Next: more 2025-2026 cases
   (`scripts/scout_repro.py`), and repeat each with/without SIE 3x to get a less noisy comparison.
2. Cause classification is weak (SIE 29% top-1 vs 33% majority). Ideas: classify the *fix-relevant*
   lines (test source + E-lines) not just the traceback, or use SIE embeddings + kNN over labelled cases.
3. `bench --mode e2e` (with vs without SIE) on cases with `reproducible_here: true`.
4. `scripts/fetch_failures.py` again (GitHub rate limit) → more labelled logs; set `GITHUB_TOKEN`.
5. Optional: torture-test workflow on a fork (`.github/workflows/torture-test.yaml`, runs=100).
6. Record the 3–4 min demo — see [DEMO.md](DEMO.md).

## Conventions

- Commit after each phase with tests green; message `phase N: <what>`.
- Reproducer lines are tagged `# heisenhound-repro`; fixes must not touch them.
- Runtime state goes in `.heisenhound/` in the *current working dir* (`actions.jsonl`,
  `index/`, `cache/`, `report.json`).
