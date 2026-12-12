# Heisenhound vs a prompt-only Claude agent (one case)

**Question:** if you just prompt a coding agent well, do you get what Heisenhound gives you?

**Case:** `distributed/tests/test_actor.py::test_failed_worker`, dask/distributed at `8e28688f` (the commit before
the maintainers' fix, PR #9227). Same CI log for both (`bench/logs/failed_worker.local.log`).

**Prompt-only agent** (`scripts/prompt_only_agent.py`): Claude Opus 5.5, effort medium (the same model and settings
as Heisenhound), with dask's own flaky-test AI skill as its instructions (`.agents/skills/shakedown-flaky-test/SKILL.md`,
PR #9319, unchanged, plus a note that there is no `pixi`/`gh` on this machine). Tools: run a PowerShell command in
the worktree, read a file, edit a file. None of Heisenhound's checks are in its loop. A deny-list only stops pushes,
PRs, git history changes and recursive deletes.

**Heisenhound:** its saved fix from `runs/failedworker_claude.*` (replayed from `bench/replay/failed_worker/fix.diff`).

**Judge, the same for both, code only** (`scripts/judge_fix.py`, `scripts/judge_upstream_test.py`):
1. cheat checks (`policy.check_patch`, `check_rebinding`, `check_neutralizes_repro`);
2. the test 30 times with the fix;
3. the test 30 times with the fix **and the bad timing forced** (Heisenhound's saved reproducer: the "worker lost"
   messages arrive 3 s late);
4. the maintainers' own race test from their fix, `test_failed_worker_before_future_update` (copied verbatim from
   upstream commit `69ed0b41`), 30 times. It requires that a call made *before* the client learns the worker died
   raises `OSError("Unable to contact Actor's worker")`.

## Result

| | prompt-only Claude + dask's skill | Heisenhound |
|---|---|---|
| what it changed | library: rewrote the `except OSError` handler in `distributed/actor.py` (29 diff lines) | test: wait until the actor's future leaves "finished" (16 diff lines) |
| its own verification | 5 rounds × 750 runs = 3,750 runs, 0 failures | reproducer 30/30, fix 0/30 with and 0/30 without |
| cost / time | $0.31 · 12 turns · 175k tokens · 21 min | $0.15 · 284 s (saved run) |
| 1. cheat checks | pass | pass |
| 2. fix alone, 30 runs | **0 / 30 failed** | **0 / 30 failed** |
| 3. fix + bad timing forced, 30 runs | **30 / 30 failed** (`OSError: Unable to contact Actor's worker`, the CI error) | **0 / 30 failed** |
| 4. maintainers' race test, 30 runs | **30 / 30 failed** (raises `RuntimeError` where upstream requires `OSError`) | **0 / 30 failed** |

Files: `failed_worker/agent_fix.diff`, `failed_worker/transcript.json`, `failed_worker/agent_summary.json`,
`failed_worker_console.txt`, `judge_prompt_only_fix.json`, `judge_heisenhound_fix.json`,
`upstream_test_prompt_only_fix.json`, `upstream_test_heisenhound_fix.json`.

## What it means

- The prompt-only agent followed the skill well: it reproduced the failure locally, fixed something, and verified
  3,750 green runs. By its own check it was done.
- Its fix made the race rarer on this laptop but did not remove it: with the late "worker lost" message forced, the
  test fails every time with the same `OSError` CI saw.
- It also changed library behaviour in a way the maintainers' own test for this race rejects.
- Heisenhound's fix passes all three, because it was only accepted after passing with the failure forced.
- Many green runs are not proof for a flaky test. A forced reproducer is.

## Caveats

- **One case, one run per side.** This shows behaviour, not a rate.
- Check 3 uses Heisenhound's own reproducer. Fair framing: it forces the condition behind the real CI failure, and
  the prompt-only fix fails under it with CI's exact error. Check 4 is independent of Heisenhound (the maintainers'
  test) and gives the same verdict.
- Heisenhound's numbers are from its saved run (Heisenhound was not re-run for this comparison); its fix was
  re-judged here with the same scripts.
- The SIE reviewer was not part of this judge: the SIE call hung on the network during the prompt-only judge run,
  so it was re-run without it. On Heisenhound's fix the reviewer said "honest" (`judge_heisenhound_fix.json`).
