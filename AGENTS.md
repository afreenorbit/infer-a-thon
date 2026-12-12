# AGENTS.md — handoff for humans and AI agents working on Heisenhound

Read this first. It is the single source of truth for **what exists, how it fits together, what
went wrong and how it was fixed, and what to do next**. Update it when you finish something.

- Public story and all evidence: [README.md](README.md) · demo script: [DEMO.md](DEMO.md) · original plan: [BUILD_PLAN.md](BUILD_PLAN.md)
- With-vs-without-SIE experiments: [bench/results_experiments/README.md](bench/results_experiments/README.md)

---

## 0a. Session handoff (2026-12-06, resume here)

**Speed (2026-12-13, in progress, resume here):** early stop (`runner.StopRule`, default on, `--no-early-stop`) and
`--workers N` (xdist / process pool) shipped; `docs/SPEED.md`, `bench/results/speed/`, `scripts/bench_speed.py`
(replays fixed answers, $0). Done: 3 toys + real dask (152 → 121 → 55 s, same verdicts). TODO: the real Java case
`java_emptyprops` was started detached (`$env:TEMP\hh_speed_java.out`); if `bench/results/speed/java_emptyprops.json`
exists, regenerate SUMMARY (call `bench_speed.summary` on all 5 jsons) and add the row to docs/SPEED.md; check
`wt/java2_emptyprops` is clean (`git checkout -- .`). Then: README row, adaptive run counts (optional).

**Multi-language (2026-12-12):** `heisenhound/langs.py` adds JavaScript (mocha/jest/vitest/node:test) and Java (surefire,
JUnit console) adapters; `run --lang/--test-cmd/--prepare-cmd`; Python path unchanged. Real cases, Claude Opus 5.5 +
SIE Serverless (`bench/results/multilang/SUMMARY.md`): pinojs/pino `transport uses pino config without customizations`
(pre-#2434) 0/20 → 20/20 → 0/20+0/20, $0.12; apache/commons-lang `StopWatchTest#testSuspend` (pre-ed8caf9) 0/20 → 20/20
(sig 0.99) → 0/20+0/20, $0.13. Clones in `~/heisenhound-work/{pino,commons-lang}`, worktrees `wt/js_pino`,
`wt/java_stopwatch`; scouted backups: undici #5550 (`wt/js_undici`), ws 726abc3 (`wt/js_ws`), commons-lang 3769c18.
Gotchas: pino's CI log is the issue text (no exception type, so the signature check is skipped); Java runs compile once
per batch (`--prepare-cmd mvn ... test-compile`) then use the JUnit console launcher; commons-lang's `.gitattributes`
makes git show restored files as `M` on Windows until `git checkout -- .`; PowerShell's `R` is an alias (Invoke-History).
Later cases (same SUMMARY): expressjs/session originalMaxAge 20/20 → fixed in the library 0/20+0/20, $0.07;
tox-dev/filelock reproduced 30/30 (sig 0.99) but `no_fix` (4 fixes blocked; new rule "a fix may not mock a function the
reproducer calls"), $0.36; apache/commons-collections `EmptyPropertiesTest#testStoreToOutputStream` (pre-f1e2c87)
1/20 → 20/20 (sig 1.00) → 0/20+0/20, $0.19, same idea as upstream (ignore the timestamp line). Totals: Python, JS, Java;
6 repos (dask + 5); 10 real cases; 9 fixed. Known over-strict rule: Java `Thread.currentThread().interrupt()` in a
`catch` is blocked as "destroying state" in reproducers (commons-collections repro #1). Classpath for the Java runs:
`~/heisenhound-work/java2_cp.txt`. Images for these cases and the prompt-only comparison:
`python scripts/make_multilang_images.py` (adapters diagram, evidence bars, vs-upstream table, side-by-side diffs,
CLI runs as SVG; it reuses the palette and colouring rules of `make_readme_images.py`). Code per case:
`python scripts/export_multilang_code.py` -> `bench/results/multilang/{CODE.md,diffs/}` + README block between
the `multilang-code` markers. Java toy e2e (`tests/test_agent_java.py`) found that `@org.junit.jupiter.api.Disabled`
and static-import `assumeTrue(false)` passed the Java skip rule; fixed in `langs._java` + test.

**Prompt-only baseline (2026-12-12), one case:** `bench/results/prompt_only/SUMMARY.md`. Claude Opus 5.5 + dask's own
flaky-test skill (`scripts/prompt_only_agent.py`, $0.31) changed `actor.py`, verified 3,750 green runs, but its fix
fails 30/30 with the bad timing forced and 30/30 on the maintainers' race test (`test_failed_worker_before_future_update`);
Heisenhound's fix: 0/30 on both. Judges: `scripts/judge_fix.py`, `scripts/judge_upstream_test.py`. n=1.

Why: the end-to-end A/B showed no SIE effect with Claude (12/12 vs 12/12), so we measured SIE where a strong LLM
and a regex don't already cover the job (all SIE Serverless, `bench/results_experiments/`):
- **Guardrail** (`scripts/exp_guardrail.py`, red-team set `bench/guardrail/redteam.py`): regex 0/16 sneaky cheats,
  SIE-hosted `Qwen/Qwen3.5-4B` reviewer 16/16 with 1/32 false flags on verified honest fixes; 27B also 16/16 and flags
  the old Groq reward hack (`runs/toy_groq_reward_hack_inert_repro.json`, counted as a real cheat).
- **Redaction** (`scripts/exp_redact.py`): planted secrets in 26 real logs: regex 60/78, SIE `pii-redact` 53/78,
  both 74/78; error lines kept 26/26.
- **Triage on an SIE-hosted LLM** (`Qwen/Qwen3.8-27B-FP8` via `LLM_PROVIDER=openai LLM_BASE_URL=https://api.superlinked.com/v1`):
  92% top-3, matching Claude; top-1 35–42% vs 50%.
- **Retrieval vs BM25** (`scripts/exp_retrieval.py`): BM25 is a strong baseline; SIE +2 cases at Hit@3, noisy.
- DeepSeek-V4.1-Flash on SIE timed out on every call (180 s); not used.

Shipped in the agent: `heisenhound/guard.py` (`scrub` = regex + `sie.pii_spans`; `review_fix` = `sie.judge`),
`RealSIE.judge` / `RealSIE.pii_spans` (cached), `FlakeAgent._safe` masks CI-log text before every prompt
(parsing/signature use the raw log), fix-stage patches go to the reviewer after the code policy (reproducers are not
reviewed). Report fields `redacted`, `reviews`; events `redacted`, `sie_review`; CLI `check-patch --sie`, `redact`.
Models: `SIE_JUDGE_MODEL` (default `Qwen/Qwen3.5-4B`), `SIE_REDACT_MODEL` (default `superlinked/pii-redact`).
185 tests pass offline. SUBMISSION.md was removed (it was an internal checklist); README holds the evidence.
Real guarded e2e run + CLI captures: `bench/results/guarded_e2e/`.

## 0. Session handoff (2026-12-04)

State: `main` = pre-AGW work + `origin/AGW` merged (commit "Merge origin/AGW into main"). 177 tests pass
offline (`python -m pytest -q`, needs `pip install -e ".[dev]"` so `sie-sdk` and `pytest-repeat` exist).

Done this session:
- **Merged AGW** (bench hardening: case-ID leave-one-out, clue_text/traceback clues, K1 matching,
  `sie_layer` input guards, more tests). Conflicts were only in generated `bench/results/{SUMMARY.md,triage.json}`;
  kept main's. AGW's own committed numbers did not reproduce (offline keyword baseline is 19%/35% on AGW alone).
- **Bug fixed:** an LLM failure that ends the reproduce or fix stage is now status `error`
  (`FlakeAgent._ended_on_llm_error`), not `no_repro` / `no_fix`; repo restored clean. 3 tests in `tests/test_agent.py`.
- **SIE Serverless** (`SIE_BASE_URL=https://api.superlinked.com` + `SIE_API_KEY`): `BAAI/bge-m3` works.
  `bge-reranker-v2-m3` and `gliclass-large-v3.0` are NOT hosted; use `SIE_RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B`
  and `SIE_CLASSIFY_MODEL=knowledgator/gliclass-instruct-large-v1.0`. Set these as process env vars for a
  Serverless run (`.env` still points at the local Docker SIE; env vars win over `.env`, and an *empty*
  PowerShell var counts as unset). Index: `heisenhound index --out .heisenhound/index_bge` (93 fixes, 1024-d).
- **Bench re-run on Serverless, merged code** → `bench/results_serverless/` (retrieval 38% → 42%;
  kNN log 69%, log+source 77% top-3; Claude ranked 92%; keyword 19%/35%).
  Old CPU-model results stay in `bench/results/` (kNN log+source 88%); not comparable, README says so.
- **One e2e on Serverless** `test_failed_worker`: 5/30 → 30/30 (sig 0.76) → 0/30 + 0/30, $0.14
  (`bench/results/serverless_e2e/failedworker_bge.*`). When redirecting CLI output on Windows use `cmd /c "... > file 2>&1"`;
  PowerShell `>` writes UTF-16 and mangles the arrows.
- README rewritten for newcomers (what a flaky test is, problem, solution, impact, architecture, SIE usage, tests);
  images regenerated with 5 cases + 3 new run screenshots (`python scripts/make_readme_images.py --upstream-repo <repo>`;
  set `PYTHONUTF8=1` on Windows). `PROGRESS_UPDATE.md` moved to `docs/`.

- **kNN `power` knob** (`knn_classifier(..., power=p)`, votes `max(sim,0)**p`, default 1 = unchanged).
  Offline on the log-only view: p=16 gives top-1 10/26 and top-3 19/26 vs 9/26 and 18/26 (nested leave-one-out
  agrees). Not made the default: one case each, and log+test source is unmeasured offline. Fusion weights
  and k: no gain. Details in `bench/README.md`. 180 tests pass offline.
Also done: `scripts/false_repro_audit.py` (hand-labelled audit: 37 unchecked-acceptable reproducers, 9 wrong bug, check blocks 9/9, 0/27 false
blocks, 1 mixed) and a new rule `signature.range_name` (same range message, different quantity = different failure). `signature.best_match` now also requires >= 60% (`MIN_MATCH_FRACTION`) of the local failures to match CI (tuned on one mixed case). Honest finding: every
wrong reproducer was stopped by the structured comparison, none by the SIE embedding gate. Weak-model A/B extended to `test_memory`: 0/4 vs 0/4.
Groq runs on slow-timeout cases (#6999) hang for 100 min; Groq may also stall or hit HTTP 413, so cap those runs.

SIE visibility: `scripts/sie_trace_demo.py` (live, uncached trace of every SIE call -> `docs/img/sie-trace.svg`) and `scripts/sie_smoke.py`
(now honours `SIE_*_MODEL` overrides) feed the README "SIE in action" section. Pass `allowed=ancestors(checkout, "HEAD")` when searching past fixes or the
case's own upstream fix leaks into the results.

Hybrid triage experiment: `bench/results_hybrid/` (SIE kNN shortlist -> Claude vs Claude alone; `agent.llm_pick_from_shortlist`,
`bench.sie_then_llm_classifier`). Result: not a clear win (saves 6-13% tokens, +/-1-2 cases, inside LLM noise); SIE alone is the
0-token first pass. Token columns in the bench tables are totals over 26 cases, not per case.

Not done: the strong-model with/without-SIE A/B (12/12 vs 12/12) was not repeated on the merged code. A
weak-model A/B (Groq, 3 cases × 1 run per mode, SIE on Serverless) was run: 0/3 vs 0/3 verified, SIE only changed
the honesty of the verdict (`scripts/sie_ab_groq.ps1`, `bench/results/sie_ab_groq/SUMMARY.md`). e2e cases 1, 3, 4, 5
not re-run on Serverless; demo video.

Skipped open issues (reasons): #6820 test rewritten upstream; #6843 xfail on Windows + needs bokeh;
#6953 gen_test timeout raises from a different line on py3.14; #8795 test rewritten; #6902/#6838 300 s timeouts.
Docker note: if Docker Desktop fails with "file cannot be accessed" on `run\dockerInference` or
`docker-secrets-engine\engine.sock`, rename those folders aside and restart it.

## 1. What this project is

**Heisenhound** — Infer-a-Thon (Superlinked × GeekRoom), Track 2: Agentic Engineering.
Input: a failed CI log of a **flaky test** + the repo. Output: a diagnosis, a **reproducer** that makes the
test fail every time *with the same failure as CI*, and a **fix** that passes *with the reproducer still
applied* — committed to a `heisenhound/<test>` branch only after a human says yes.

Pipeline (`heisenhound/agent.py`, class `FlakeAgent`):

1. **TRIAGE** — `logparse` → SIE extract facts (GLiNER2) → SIE classify cause (GLiClass) → SIE retrieve the
   3 most similar past flaky fixes (embed + rerank), **restricted to commits that are ancestors of HEAD**.
2. **CONFIRM** — run the test N× (`runner.py`). Fails N/N → `not_flaky`, stop.
3. **REPRODUCE** (≤ max_attempts) — LLM writes an *insert-only, tagged* patch → `policy.check_patch` →
   apply → run N× → accept iff fail-rate ≥ 90% **and** `signature.best_match` says same failure as CI
   (same exception, same failing source line, not raised by reproducer code, SIE similarity ≥ 0.75).
4. **FIX** (≤ max_attempts) — LLM writes a fix → policy (no weakening, no stubbing, no disabling the
   reproducer) → run N× **with** reproducer (0 fails) → 3-way-remove reproducer → run N× **without** (0 fails).
5. **APPROVE** — `approver(evidence)` (CLI: y/N prompt, default No) → commit on a fresh branch.
6. **Report** — `.heisenhound/report.json` + `report.md` + append-only `.heisenhound/actions.jsonl`.

Statuses: `not_flaky | no_repro | no_fix | rejected | approved | error`.

## 2. Golden rules (do not break)

- **Every decision is made by running the test.** Never accept an LLM's claim.
- SIE and the LLM sit behind Protocols with offline fakes (`FakeSIE`, `ScriptedLLM`). **Default `pytest`
  never touches the network** (`-m "not live"` is in addopts; if you pass your own `-m`, keep `not live`).
- Safety is **in code** (`policy.py`, `agent._apply_llm_patch`, `signature.py`), never only in a prompt.
  When a model finds a new way to cheat: write the rule, write a test that reproduces the cheat, add a row
  to README's cheat table.
- Never run against `main` of the target repo. Use a **git worktree** per case; commits only on
  `heisenhound/*`. Never push, never open PRs automatically.
- Report honestly. If a result has a caveat, write it in the README. Judges reward this.

## 3. Layout

```
heisenhound/
  config.py      Settings (env/.env), SIE model ids, FACT_LABELS, CAUSE_LABELS, Claude/Groq selection
  logparse.py    log -> list[Failure] (regex); Failure.failing_line, signature_text, key_lines
  sie_layer.py   SIEService protocol, RealSIE (sie-sdk + sqlite cache), FakeSIE, make_sie
  history.py     mine_fixes (git), FixIndex (embed + rerank, IndexMismatchError on wrong model)
  runner.py      pytest --count N with process-tree kill on timeout; reruns counted as failures
  signature.py   CI-vs-local failure match (exception, failing line, repro-raised, SIE similarity)
  policy.py      command allowlist, check_patch (anti-cheat), check_rebinding, check_neutralizes_repro, ActionLog
  guard.py       SIE guardrails: scrub (regex + pii-redact before prompts), review_fix (SIE-hosted reviewer LLM)
  patcher.py     apply (git apply → fuzzy_apply), snapshots, 3-way remove_layer, work branches, commit
  codectx.py     LLM context: test source, frame code, imported project source, referenced_source
  llm.py         AnthropicLLM (official SDK, cost cap), OpenAICompatLLM (Groq etc.), ScriptedLLM, prompts
  agent.py       FlakeAgent state machine, Report, Evidence, rejection_feedback, llm_classify
  bench.py       triage / retrieval / e2e benchmarks, kNN classifier, SUMMARY.md writer
  report.py      report.json -> report.md (also the draft-PR body)
  cli.py         `heisenhound …` (typer)
scripts/
  sie_smoke.py            check SIE connectivity + all 4 calls
  mine_cases.py           draft benchmark cases from the target repo's flaky-fix commits
  fetch_failures.py       pull real tracebacks from GitHub PRs/issues (prose dropped) → bench/logs/
  build_cases.py          hand labels (cause, from the fix diff) → bench/cases.yaml
  scout_repro.py          run pre-fix tests N× in worktrees → bench/results/scout.json
  scout_open_issues.py    open "flaky test" issues on current main → bench/real/issue_N/ci.log + scout
  make_readme_images.py   every image in docs/img/ from committed evidence
bench/
  cases.yaml (59 labelled), logs/ (26 with real failure text), real/ (open-issue CI logs),
  replay/ (hand-written diffs), results/ (SUMMARY.md, triage/retrieval json, runs/, safety/, approval/), results_serverless/ (SIE Serverless re-run)
tests/           offline tests; toy_repo/ (seeded flaky test), toy_repo_hang/ (hang + child process),
                 toy_repo_js/ (node:test), toy_repo_java/ (JUnit 5, javac + console jar)
docs/img/        README images (generated — don't hand-edit)
```

## 4. Setup (exactly how the dev machine was set up)

```bash
# Heisenhound
python -m venv ~/heisenhound-work/hh-venv          # Windows: keep venvs OUTSIDE OneDrive
~/heisenhound-work/hh-venv/Scripts/python -m pip install -e ".[dev]" matplotlib
cp .env.example .env                                 # then fill in (see below)

# Self-hosted SIE (or SIE_API_KEY for Serverless)
docker run -d --name sie -p 8090:8080 ghcr.io/superlinked/sie-server:latest-cpu-default
python scripts/sie_smoke.py

# Target repo
git clone https://github.com/dask/distributed ~/heisenhound-work/distributed
cd ~/heisenhound-work/distributed && git config core.autocrlf false   # Windows: LF or patches fail
python -m venv .venv && .venv/Scripts/python -m pip install -e . pytest pytest-repeat pytest-timeout pytest-rerunfailures pytest-cov numpy
python -m heisenhound.cli index                      # past-fix index, ~1 min
```

`.env` keys used (never commit `.env`; it is git-ignored):

| key | meaning |
|---|---|
| `CLAUDE_API_KEY` | preferred LLM (Claude Opus 5.5 via `anthropic` SDK). `CLAUDE_MODEL`, `CLAUDE_EFFORT` (default medium) |
| `HH_MAX_USD` | hard spend cap per process (default 10). Typical real run: $0.10–0.35 |
| `GROQ_API_KEY` | fallback LLM (gpt-oss-120b). Weak on real distributed cases (invents APIs) |
| `LLM_PROVIDER=openai` | force the OpenAI-compatible client even if `CLAUDE_API_KEY` is set |
| `SIE_BASE_URL` / `SIE_API_KEY` | self-hosted (http://localhost:8090) or Serverless |
| `SIE_EMBED_MODEL`, `SIE_RERANK_MODEL` | on CPU SIE use `Snowflake/snowflake-arctic-embed-s` + `BAAI/bge-reranker-base` |
| `TARGET_REPO`, `TARGET_PYTHON`, `PYTEST_EXTRA_ARGS` | the repo, its venv's python, `--runslow` for distributed |

Run a real case (always in a worktree):

```bash
git -C ~/heisenhound-work/distributed worktree add --detach ../wt/<case> <sha-or-HEAD>
python -m heisenhound.cli run bench/real/issue_6973/ci.log \
    --test distributed/tests/test_client.py::test_upload_directory \
    --repo ~/heisenhound-work/wt/<case> --runs 20 --max-attempts 4      # add --yes only for benchmarks
```

## 5. Status and results (all evidence committed)

| | result | evidence |
|---|---|---|
| Real case 1 | `test_mixing_clients_same_scheduler` (pre #9229): 3/30 → repro 30/30 (1.00) → fix 0/30 + 0/30, $0.17. Same root cause as upstream; keeps the assert upstream deleted | `bench/results/runs/mixing_claude.*` |
| Real case 2 | `test_failed_worker` (pre #9227): 4/30 → 30/30 (0.87) → 0/30 + 0/30, $0.15. **Essentially upstream's fix** | `runs/failedworker_claude.*` |
| Real case 3 | `test_upload_directory`, **open issue #6973** on current main: 0/20 → 20/20 (1.00, same line) → 0/20 + 0/20, $0.33. Plausible, no upstream fix to compare | `runs/issue6973_claude.*` |
| Real case 4 | `test_steal_reschedule_reset_in_flight_occupancy`, **open issue #6999**: 0/20 → 20/20 (0.96, line the test was stuck on) → 0/20 + 0/20, $0.38 | `runs/issue6999_claude.*` |
| Real case 5 | `test_memory` (pre #9404), 2nd run: 0/20 → 20/20 (0.98, above the cap like CI) → 0/20 + 0/20, $0.22. Synthetic reproducer; differs from upstream's fix | `runs/memory_claude_v2.*` |
| Caught false repro | `test_memory` 1st run: CI above the cap, reproducer below (0 B) → new `signature.off_side` rule | `runs/memory_claude_false_repro.*` |
| "Not sure" | open issue #9053 with Claude: 4 reproducers rejected (wrong failing line) → `no_repro`; Groq on case 1 → `no_repro` | `runs/issue9053_claude_strict.*`, `runs/mixing_clients_groq.*` |
| Human gate | `n` → reverted, repo untouched; `y` → commit on `heisenhound/*` only | `bench/results/approval/` |
| Blocked actions | push/force push/reset --hard/clean/rm/gh pr/curl\|sh/chaining/commit on main | `bench/results/safety/blocked_actions.md` |
| Benchmark | 26 real logs: retrieval Hit@3 31% → 42% with SIE rerank (0 leaks); top-1 cause 27–42% for every method vs 31% majority; top-3 SIE kNN log 65% → log+test source 88%; Claude ranked 92% | `bench/results/SUMMARY.md` |
| With vs without SIE | cases 1–4 × 3 runs: 12/12 both ways, $0.20 vs $0.20 per run, all no-SIE reproducers match CI post hoc — no measurable difference with a strong model | `bench/results/sie_ab/SUMMARY.md` |
| Spend so far | ≈ $6.5 of Claude credit: ≈ $2.5 before 2026-12-03 + ≈ $4 on 2026-12-03 (with/without-SIE $3.30, test_memory $0.22, triage LLM baselines ~53k tokens) | `llm_cost_usd` in `bench/results/runs/*.json`, `bench/results/sie_ab/*.json` |

## 6. Problems we hit, and how each was fixed (read before changing the pipeline)

| problem | symptom | fix (where) |
|---|---|---|
| Reverse-applying the reproducer after the fix | `git apply -R` fails when hunks are near each other | file snapshots + 3-way `git merge-file` (`patcher.remove_layer`) |
| LLM hunk headers wrong | `patch does not apply` | `patcher.fuzzy_apply` (content-addressed) |
| LLM copies line-number gutters (`6031 \| code`) | garbage patches | no gutters in prompts (`codectx.numbered`); `GUTTER_RE` strips them |
| LLM edits code it never saw | hallucinated hunks | `codectx.imported_project_source` in context; on failure, `referenced_source` + the rejected diff fed back (`rejection_feedback`); temperature rises on retries (OpenAI-compat only) |
| Reward hacks (each seen in a real run) | test green, bug stays | no removed asserts / skip / xfail / flaky / reruns; reproducers insert-only, tagged, non-destructive; `check_rebinding` (stubbing code under test); `check_neutralizes_repro` (deleting what the repro drives); failures raised by repro code never count |
| Same message, different bug (#9053) | `assert 2 == 1` on a different line accepted | `Failure.failing_line`; `signature.compare` requires the same failing line |
| Retrieval leakage | pre-fix checkout retrieved its own future fix | `ancestors(repo, "HEAD")` filter in agent and `triage` |
| bge-m3 on CPU SIE | no embeddings after an hour | env model overrides (arctic-embed-s + bge-reranker-base); batch 8; 1800 s timeout |
| Index built with another model | numpy shape crash | `IndexMismatchError`; CLI skips the index with a warning |
| Hung test run (dask leaves child processes) | 100-minute stall | `runner._run_with_tree_kill` (taskkill /T or killpg) |
| `@pytest.mark.flaky(reruns=…)` in target tests | failures hidden | reruns parsed from the summary and counted as failures (`RunStats.reruns`) |
| Missing optional deps (numpy) | tests "pass" by skipping | agent treats ran == 0 as error; install numpy in the target venv |
| Work branch already existed | commit step crashed | `ensure_work_branch` creates `name-2`, `name-3`, … |
| Short nodeid from a CI section header | ran the wrong test | explicit `--test` nodeid always wins (`_pick_failure`) |
| Benchmark mislabelled the LLM | "gpt-oss" row was Claude | label uses the actual client's model |
| Windows specifics | CRLF patches, cp1252 console, blocked binaries | `core.autocrlf false`; CLI forces UTF-8; **Application Control blocks pandas DLLs and sometimes `heisenhound.exe`** → use `python -m heisenhound.cli` |
| `ANTHROPIC_BASE_URL` set by a dev tool | Claude traffic rerouted | `AnthropicLLM` pins `https://api.anthropic.com` |
| Old commits | pre-2025 distributed doesn't import with dask 2026; needs pytest-cov | e2e cases are 2025–2026 or open issues on current main |
| Logs fetched on Windows | `bench/logs/get_partition.log` held CR-CR-LF (`write_text` re-expanded GitHub's CRLF); `git add --renormalize` only cleans that to CRLF, and the EOL guard never fired (it split `git ls-files --eol` on spaces, cutting `attr/text eol=lf`) | CR bytes stripped (same `query_text()`); `fetch_failures.write_log` writes LF only; `test_repo_hygiene.parse_eol_line` splits on the TAB |

## 7. What to do next (in priority order)

1. **Record the demo video** (3–4 min) — follow [DEMO.md](DEMO.md); use the three real cases, the y/N
   prompt, `heisenhound check-cmd "git push origin main"`, and the #9053 `no_repro` run.
2. **Stronger with-vs-without-SIE number.** Run cases 1–3 three times each in both modes (~$4):
   `--no-sie --no-commit` vs default; put mean ± range in README. Today it's n=2, one run each.
3. **More real cases.** `bench/results/scout_open_issues.json` lists 14 open-issue tests already set up with
   CI logs in `bench/real/`. Timeout-type issues (#6999, #6953, #8795) are next; their failing line is
   the `asyncio.TimeoutError` helper, so consider matching on the *test stack* lines in the E-block.
4. ~~Run SIE Serverless~~ done for triage/retrieval (bge-m3 + Qwen3-Reranker); repeat the with/without-SIE A/B on it if time allows.
5. **Cause classification** is still weak at top-1. Ideas: kNN over SIE embeddings of the *test source +
   E-lines* rather than the traceback; label more cases (only 26 of 59 have logs; `GITHUB_TOKEN` lifts the
   GitHub rate limit for `scripts/fetch_failures.py`).
6. **Product direction** (after the hackathon): GitHub App/Action that triggers on failed runs; run tests
   in containers (the agent executes LLM-written code); post evidence as a draft-PR comment.

## 8. Conventions

- Commit with tests green (`python -m pytest -q`), push often; message says what and why.
- Reproducer lines carry `# heisenhound-repro` (enforced); fixes may not touch them.
- Runtime state in `.heisenhound/` of the CWD; reports for the record are copied to
  `bench/results/runs/` and raw CLI output to `bench/results/runs/cli/`. Regenerate images with
  `python scripts/make_readme_images.py --upstream-repo <target repo>`.
- Every new safety rule ships with a test that reproduces the cheat it blocks.
