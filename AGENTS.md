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
| 0 | Setup, config, SIE smoke script | done |
| 1 | `logparse.py` + tests | done |
| 2 | `sie_layer.py` | todo |
| 3 | `history.py` | todo |
| 4 | `runner.py` + toy repo | todo |
| 5 | `signature.py` | todo |
| 6 | `policy.py`, `patcher.py` | todo |
| 7 | `llm.py` | todo |
| 8 | `agent.py` | todo |
| 9 | `cli.py` | todo |
| 10 | benchmark | todo |
| 11 | demo + submission | todo |

## Conventions

- Commit after each phase with tests green; message `phase N: <what>`.
- Reproducer lines are tagged `# heisenhound-repro`; fixes must not touch them.
- Runtime state goes in `.heisenhound/` in the *current working dir* (`actions.jsonl`,
  `index/`, `cache/`, `report.json`).
