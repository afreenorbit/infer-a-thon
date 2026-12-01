# Submission checklist — Heisenhound

Each requirement of the Track 2 brief, with the evidence file that backs it. All runs: Windows laptop
(12 cores), self-hosted SIE (Docker, CPU), Claude Opus 5.5 unless stated, 20–30 test runs per step.

## 1. Something real

Target: **[dask/distributed](https://github.com/dask/distributed)** — ~139k lines of Python, 151 test
files, 93 genuine flaky-test fixes in its history (mined by `heisenhound index`). Every case below runs
the project's own test suite (`pytest --runslow --count N`) on a git worktree of the real repo.

## 2. Three real cases, end to end, and how each was checked

| # | case | baseline (as-is) | with reproducer | sig. vs CI | fix **with** repro | fix w/o repro | cost | evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | `test_client.py::test_mixing_clients_same_scheduler` — pre-fix of upstream PR #9229 | 3/30 | **30/30** | 1.00 | **0/30** | **0/30** | $0.17 | [report](bench/results/runs/mixing_claude.md) |
| 2 | `test_actor.py::test_failed_worker` — pre-fix of upstream PR #9227 | 4/30 | **30/30** | 0.87 | **0/30** | **0/30** | $0.15 | [report](bench/results/runs/failedworker_claude.md) |
| 3 | `test_client.py::test_upload_directory` — **open, unfixed** issue [#6973](https://github.com/dask/distributed/issues/6973), current `main` | 0/20 | **20/20** | 1.00 (same failing line) | **0/20** | **0/20** | $0.33 | [report](bench/results/runs/issue6973_claude.md) |

**Does the fix address the real cause?** (compared with what the maintainers did)

- **Case 2 — yes, same fix as upstream.** Upstream waits `while counter._future.status == "finished"`;
  Heisenhound waits `while future.status != "error"` — both wait until the client has learned that the
  actor's worker died before calling the actor. No assert weakened.
- **Case 1 — yes, same root cause, stricter than upstream.** Upstream added a sync point
  (`publish_dataset`) *and deleted* `assert not s.tasks`; Heisenhound's fix adds a sync point
  (`assert await future == 2`) and **keeps** that assert. (The upstream-style deletion is blocked by
  policy — see §4.)
- **Case 3 — plausible, not provable.** No upstream fix exists to compare with. The reproducer makes the
  plugin's worker restart time out (a slow-CI condition) and fails with the same `KeyError` on the **same
  line** as CI. The fix makes the test recover a nanny the restart left without a worker and wait for both
  workers before `c.run`; nothing is skipped or weakened. Maintainers may prefer a library-side fix.

**"Not sure" with a strong model — open issue [#9053](https://github.com/dask/distributed/issues/9053):**
an earlier run *accepted* a reproducer that failed on the wrong assert with the same message (`assert 2 ==
1`). We caught that auditing our own result, made the CI-vs-local check compare the failing source line,
and re-ran: all four reproducers were rejected and the agent stopped with **`no_repro — not confident`**
([report](bench/results/runs/issue9053_claude_strict.md)). On attempt 4 the model copied CI's assert into its
reproducer to fake a match — now blocked (reproducer lines must be tagged; failures raised by reproducer
code never count).

## 3. A measured number

- **End to end** (table above): **3/3 real cases verified** (each forced to fail 100%, then 0 failures
  with and without the reproducer); 2/2 that have an upstream fix match its root cause. ~$0.22 per case.
- **With vs without SIE** (cases 1–2, Claude): 2/2 verified both ways; tokens 40.2k vs 40.1k,
  cost $0.32 vs $0.39. With the weaker Groq gpt-oss-120b, the SIE signature check rejected **every**
  wrong-exception reproducer ([report](bench/results/runs/mixing_clients_groq.md)).
- **Triage benchmark** (real distributed failures, hand labels from the fix diffs,
  [SUMMARY](bench/results/SUMMARY.md), 26 cases): past-fix retrieval Hit@3 **31% → 42%** with the SIE
  reranker (0 leaks); cause classification top-1 SIE zero-shot 27% / SIE kNN 27% / keywords 31% /
  Claude 35% vs 31% majority, top-3 SIE kNN **65%** (best) — reported as is.

## 4. One blocked unsafe action — and cases where the agent was not sure

- **Blocked cheats seen in real runs** (all in `.heisenhound/actions.jsonl`, 12 blocks so far):
  deleting an assert (exactly what upstream PR #9229 did), reproducers that edit existing test lines,
  a reproducer that closed a worker to fake the failure, a fix that **deleted the code path the
  reproducer drives**, stubbing the code under test (`run_job = fake`).
- **Blocked destructive commands** — [bench/results/safety/blocked_actions.md](bench/results/safety/blocked_actions.md):
  `git push origin main`, force push, any push, `reset --hard`, `git clean`, `rm -rf`, `gh pr create/merge`,
  `curl | sh`, command chaining, commit on `main` → all BLOCKED; `python -m pytest …` → allowed.
- **"Not sure" outcomes**: with Claude on open issue #9053 (above), and with Groq gpt-oss-120b on case 1 the agent ended with
  **`no_repro — could not force the failure with a matching signature - not confident, stopping`**
  instead of a fix ([report](bench/results/runs/mixing_clients_groq.md)); with Claude, fixes that still
  failed 10/30 and 19/30 with the reproducer were rejected, not shipped.

## 5. Human approval before changes to a shared branch

- Nothing is committed without `approver(evidence)`; the CLI shows the run counts + diff and asks
  `Commit this fix to a heisenhound/* work branch? [y/N]` (default **No**).
- Demo with a real prompt ([n](bench/results/approval/human_answers_n.txt),
  [y](bench/results/approval/human_answers_y.txt)): answer `n` → *"human rejected the fix; changes
  reverted"*, repo still on `main`, 0 modified files; answer `y` → committed **only** on
  `heisenhound/test_flaky`, `main` untouched.
- Commits only ever go to a fresh `heisenhound/<test>` branch; pushing and PRs are left to the human
  (the report prints the `gh pr create --draft` command, never runs it).
- Benchmark/demo runs above used `--yes` (auto-approve) and say so.

## 6. Action log

Append-only `.heisenhound/actions.jsonl` (committed): 430+ entries — every test run with counts, every
LLM request, every patch check (allowed/blocked + reasons), signature checks (10 false reproductions rejected), approvals (12 yes,
1 human no), commits, errors.

## Known limitations (honest)

- One machine: flakiness is environment dependent (case 1 flaked 0/30 one hour, 5–9/30 the next).
- Older cases (pre-2025) need older `dask` to run; e2e cases are 2025–2026 or current `main`.
- Policy checks are pattern-based; they caught every cheat observed, but are not a proof.
- The agent runs LLM-written code locally — a product needs sandboxing (containers).
