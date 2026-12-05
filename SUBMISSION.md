# Submission checklist — Heisenhound

Each requirement of the Track 2 brief, with the evidence file that backs it. All runs: Windows laptop
(12 cores), self-hosted SIE (Docker, CPU) for the cases below, Claude Opus 5.5 unless stated, 20–30 test
runs per step. The triage benchmark was re-run on the merged code against **SIE Serverless** (§3); one
end-to-end case was re-run on Serverless too (§3). Tests: **177 pass offline** (`python -m pytest -q`).

## 1. Something real

Target: **[dask/distributed](https://github.com/dask/distributed)** — ~139k lines of Python, 151 test
files, 93 genuine flaky-test fixes in its history (mined by `heisenhound index`). Every case below runs
the project's own test suite (`pytest --runslow --count N`) on a git worktree of the real repo.

## 2. Five real cases, end to end, and how each was checked

| # | case | baseline (as-is) | with reproducer | sig. vs CI | fix **with** repro | fix w/o repro | cost | evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | `test_client.py::test_mixing_clients_same_scheduler` — pre-fix of upstream PR #9229 | 3/30 | **30/30** | 1.00 | **0/30** | **0/30** | $0.17 | [report](bench/results/runs/mixing_claude.md) |
| 2 | `test_actor.py::test_failed_worker` — pre-fix of upstream PR #9227 | 4/30 | **30/30** | 0.87 | **0/30** | **0/30** | $0.15 | [report](bench/results/runs/failedworker_claude.md) |
| 3 | `test_client.py::test_upload_directory` — **open, unfixed** issue [#6973](https://github.com/dask/distributed/issues/6973), current `main` | 0/20 | **20/20** | 1.00 (same failing line) | **0/20** | **0/20** | $0.33 | [report](bench/results/runs/issue6973_claude.md) |
| 4 | `test_steal.py::test_steal_reschedule_reset_in_flight_occupancy` — **open, unfixed** issue [#6999](https://github.com/dask/distributed/issues/6999) (30 s test timeout), current `main` | 0/20 | **20/20** | 0.96 (same line the test was stuck on) | **0/20** | **0/20** | $0.38 | [report](bench/results/runs/issue6999_claude.md) |
| 5 | `test_scheduler.py::test_memory` — pre-fix of upstream PR #9404 (second run, after the side check below) | 0/20 | **20/20** | 0.98 (value **above** the 170 MiB cap, like CI) | **0/20** | **0/20** | $0.22 | [report](bench/results/runs/memory_claude_v2.md) |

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
- **Case 4 — plausible, not provable.** No upstream fix. CI timed out with the test suspended at
  `test_steal.py:1105`, waiting for a task to appear in `w0.state.ready`; the reproducer gives w0 a slot
  for every task so `ready` stays empty, and the test hangs on that same line. The fix pins one more
  blocking task to w0 than it has slots, so one always waits in `ready`.
- **Case 5 — verified, but a different fix from upstream, and the reproducer is synthetic.** CI read
  171.7 MiB of recent unmanaged memory against a 150–170 MiB window (1.7 MiB over: allocator/import
  noise). Upstream widened the bounds. The reproducer allocates 30 MiB of fresh unmanaged memory on the
  worker before the leak starts (→ 186.96 MiB, same side as CI). The fix waits one
  `recent-to-old-time` window and then asserts that the baseline is clean, so pre-existing noise ages
  into "old" memory; it adds asserts and removes none. Whether CI's 1.7 MiB came from exactly this
  kind of noise is not provable.

**A false reproduction we caught — `test_memory`, first run
([report](bench/results/runs/memory_claude_false_repro.md), not counted above).** The agent "verified"
20/20 → 0/20, but auditing it we saw CI failed **above** the window (171.7 MiB > 170) while the
reproducer read **0 B** (< 150): same message, opposite bug (a timing gap, not extra memory). New rule
`signature.off_side` rejects a reproducer whose measured value misses the expected range on the other
side from CI. The re-run (case 5) produced an "above" reproducer that passed the check.

**"Not sure" with a strong model — open issue [#9053](https://github.com/dask/distributed/issues/9053):**
an earlier run *accepted* a reproducer that failed on the wrong assert with the same message (`assert 2 ==
1`). We caught that auditing our own result, made the CI-vs-local check compare the failing source line,
and re-ran: all four reproducers were rejected and the agent stopped with **`no_repro — not confident`**
([report](bench/results/runs/issue9053_claude_strict.md)). On attempt 4 the model copied CI's assert into its
reproducer to fake a match — now blocked (reproducer lines must be tagged; failures raised by reproducer
code never count).

## 3. A measured number

- **End to end** (table above): **5 real cases verified** (each forced to fail 100% with the same
  failure as CI, then 0 failures with and without the reproducer), two of them open upstream issues; a 6th (#9053) ended honestly in `no_repro`;
  2/3 that have an upstream fix match its root cause (case 5 fixes the test differently). ~$0.25 per case.
  One false reproduction (test_memory, first run) was caught by our audit and is now refused in code.
- **With vs without SIE** (cases 1–4, Claude, 3 runs each per mode, one at a time,
  [SUMMARY](bench/results/sie_ab/SUMMARY.md)): **12/12 verified both ways**; mean cost $0.20 vs $0.20,
  tokens 23.4k vs 22.0k; every no-SIE reproducer also matched CI when checked afterwards. No measurable
  difference with a strong model. With the weaker Groq gpt-oss-120b, every wrong-exception reproducer was
  rejected by the check ([report](bench/results/runs/mixing_clients_groq.md)).
- **False-reproduction audit** ([SUMMARY](bench/results/false_repro_audit/SUMMARY.md)): of 37 recorded LLM
  reproducer attempts that an unchecked agent would have accepted (failed >= 90% of runs), **9 (24%) were the wrong bug** (Claude 5 of 32, Groq 4 of 5); the check blocked **9 of 9** and blocked 0 of the 27 right ones (one more attempt was mixed, with both CI's failure and a different one; it was accepted until we added the 60%-of-failures-must-match rule, now it is blocked).
  Caveats: 5 of the 9 are the #9053 and `test_memory` cases the same-line and same-side rules were written
  for; all 9 were stopped by the structured comparison (exception, line, value side), none by the SIE
  embedding-similarity gate; attempts repeat across runs, so it is a tally, not a rate.
- **With vs without SIE, weaker model** (Groq gpt-oss-120b, 4 cases x 1 run per mode, SIE on Serverless,
  [SUMMARY](bench/results/sie_ab_groq/SUMMARY.md)): **0/4 verified with SIE, 0/4 without**, so SIE did not
  raise the success rate. Without SIE the agent accepted a reproducer that failed 30/30 with an invented-API
  `AttributeError` (CI: `FutureCancelledError`), spent 4 fix attempts on it and ended `no_fix`. With SIE the
  same case ended `no_repro: not confident`. n = 1 per cell; read it as behaviour, not a rate.
- **Triage benchmark, SIE Serverless, merged code** (26 real distributed failures, hand labels from the
  fix diffs, bge-m3 embeddings, [SUMMARY](bench/results_serverless/SUMMARY.md)): past-fix retrieval Hit@3
  **38% dense → 42% with the SIE reranker** (0 leaks). Cause classification: top-1 is weak for every cheap
  method (SIE zero-shot 0%, SIE kNN 38%, keywords 19%, Claude raw log 31%, vs 31% for always guessing the
  majority). Top-3: SIE kNN over log embeddings **69%** → over **log + the failing test's source 77%**
  (no LLM tokens, under 3 ms/case); Claude ranked top-3 from log + source **92%** (top-1 50%, 34k tokens).
  Serverless did not host `bge-reranker-v2-m3` or `gliclass-large-v3.0`, so this run used
  `Qwen/Qwen3-Reranker-0.6B` and `gliclass-instruct-large-v1.0`.
- **SIE alone vs LLM alone vs both** ([SUMMARY](bench/results_hybrid/SUMMARY.md), same 26 cases, Claude Opus 5.5):
  SIE kNN alone 35% top-1 / 77% top-3 at **0 tokens**; Claude on key lines 38% / 85% (18.1k tokens total);
  **SIE shortlist then Claude on key lines 42% / 88% (15.7k)**; Claude on log + source 50% / 88% (34.2k);
  SIE shortlist then Claude on log + source 46% / 92% (32.1k). The shortlist saves 6-13% of tokens and the
  accuracy differences are 1 to 2 cases, inside run-to-run LLM noise (the same Claude row scored 92% top-3 in one
  run and 88% in the next). The supportable claim is the token-free first pass, not that SIE improves the LLM.
- **Earlier triage run, self-hosted CPU SIE** (small models, before the merge,
  [SUMMARY](bench/results/SUMMARY.md)): retrieval **31% → 42%**, SIE kNN top-3 **65% → 88%** with test
  source, Claude ranked 92%. Different models and older bench code, so the two runs are not directly
  comparable. With n = 26 one case is 3.8 points. After the merge the keyword baseline returns nothing when
  no keyword matches, which is why it reads 19% / 35% instead of 31% / 62%.
- **One end-to-end case on SIE Serverless, merged code** (`test_failed_worker`, bge-m3 index of 93 past
  fixes, [report](bench/results/serverless_e2e/failedworker_bge.json)): 5/30 → reproducer **30/30**
  (signature 0.76) → fix **0/30 + 0/30**, $0.14, approved with the repo left clean.

## SIE usage, shown

Live trace of every SIE call (`extract`, `encode`, `score`) on one real CI failure, the model used for each, where in the
code it happens, and a Serverless smoke test: README section "SIE in action" (`docs/img/sie-trace.svg`,
`docs/img/sie-smoke.svg`; `python scripts/sie_trace_demo.py`, `python scripts/sie_smoke.py`; text in
`bench/results/sie_trace/`).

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

## 7. Robustness fix since the first draft

An LLM failure (for example a Claude connection error) used to end a run as `no_repro` or `no_fix`, which
reads like a verdict about the bug. Such a run now ends as `error` with the LLM message, and the repo is left
clean. Three tests cover it (`tests/test_agent.py`: LLM error while reproducing, while fixing, and after a
rejected attempt). A connection error did occur in the with/without-SIE runs; that report is kept as
`sie_ab/*_llm_connection_error.*`.

## Known limitations (honest)

- The 12/12 with-vs-without-SIE runs were collected before the merge and on self-hosted SIE; only one case
  was re-run end to end on the merged code.

- One machine: flakiness is environment dependent (case 1 flaked 0/30 one hour, 5–9/30 the next).
- Older cases (pre-2025) need older `dask` to run; e2e cases are 2025–2026 or current `main`.
- Policy checks are pattern-based; they caught every cheat observed, but are not a proof.
- The agent runs LLM-written code locally — a product needs sandboxing (containers).
