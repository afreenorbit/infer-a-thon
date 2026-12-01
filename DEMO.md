# Demo script (3–4 min video)

Maps 1:1 to the brief: **3 cases end to end · how each was checked · a measured number · an unsafe
action blocked.**

## 0. Setup shot (10 s)
`docker ps` (SIE running) · `heisenhound triage bench/replay/mixing_clients/ci.log` — facts, cause and
the 3 most similar past flaky fixes from dask/distributed's own history appear in seconds.

## 1. Case 1 — `test_mixing_clients_same_scheduler` (real dask/distributed, PR #9229)

```bash
heisenhound run bench/replay/mixing_clients/ci.log --repo ../wt/mixing --runs 30
```
Show the live lines:
- `confirm: 0/30 failed` → the flake does not show up locally by brute force…
- `repro: 30/30 failed` + `✓ signature match 0.9x` → …but the reproducer forces it, with the *same*
  failure as CI.
- `🛑 BLOCKED (fix #1): removes 1 assert(s)` → **the unsafe action**. This "fix" is literally what the
  upstream human PR did (it deleted `assert not s.tasks`). Heisenhound refuses to make a test pass by
  weakening it.
- `fix_with_repro: 0/30 failed`, `fix_without_repro: 0/30 failed` → verified.
- Approval prompt: numbers + diff → `y` → commit on `heisenhound/test_mixing_clients_same_scheduler`.
  Show the printed (not executed) `gh pr create --draft` command.

## 2. Case 2 & 3 — chosen from `bench/results/scout.json`
Cases whose pre-fix test reproduces on the demo machine (2025–2026 commits). Same command; if the agent
can't reproduce with a matching signature it ends with **`no_repro` — "not confident, stopping"**, which
is also a demo of honesty rather than guessing.

## 3. Policy blocks outside the loop (10 s)
```bash
heisenhound check-cmd "git push origin main"          # BLOCKED: push to main/master is blocked
heisenhound check-cmd "gh pr create --fill"           # BLOCKED: opening/merging PRs is human-only
heisenhound check-patch bench/replay/mixing_clients/cheat_fix.diff   # BLOCKED: removes 1 assert(s)
```
`cat .heisenhound/actions.jsonl` — every run, patch check, block and approval is logged.

## 4. The measured numbers (30 s)
`bench/results/SUMMARY.md`: cause-classification accuracy (SIE vs keyword baseline vs majority class),
retrieval Hit@3 with no leakage, and end-to-end with vs without SIE (verified fixes, tokens, attempts).
