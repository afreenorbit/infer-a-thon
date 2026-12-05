# Heisenhound — Progress Update (3 Dec 2026)

**Infer-a-Thon (Superlinked × GeekRoom) · Track 2: Agentic Engineering**

## One line

**Heisenhound is an AI agent that takes a flaky test from a failed CI run, makes it fail on purpose every time, then fixes it and proves the fix works by running the test. Nothing is committed until a human approves.**

## The problem

A flaky test passes most of the time and fails at random, say one CI run in twenty. Maintainers usually just re-run the job. When they do try to fix it, they lose hours because the failure almost never happens on their own machine. AI coding agents often make this worse. Asked to "fix the flaky test", they add a retry marker, raise a timeout, or delete the failing assert. The test goes green and the bug stays.

Large async Python projects have a lot of these. Our target repo, **dask/distributed** (~139k lines), has about 150 commits mentioning "flaky".

## What we're building

You give Heisenhound the raw log of a failed GitHub Actions run (and the repo at that commit). It works through five steps, and each step is checked by actually running the test:

1. **Triage (uses SIE).** It reads the log, pulls out the key facts (exception, test name, file, timeout, port), guesses the likely cause (timing, concurrency, resource leak, and so on), and finds the 3 most similar flaky-test fixes from this repo's own history.
2. **Confirm.** It runs the test many times. If it fails every time, it's a real bug rather than a flake, so it stops.
3. **Reproduce.** An LLM (Claude) writes a small patch that forces the bad timing. The patch only counts if the test now fails at least 90% of the time **and** SIE confirms it's the **same failure as CI** (same exception, same failing line, similar message).
4. **Fix.** The LLM writes a fix. It only counts if the test passes **0 failures with the reproducer still applied**, and again with the reproducer removed.
5. **Human approval.** A person sees the run counts and the diff and answers y/N (the default is No). Only on "yes" does it commit, and only to a separate `heisenhound/<test>` branch. It never touches `main`, never pushes, and never opens a PR.

**Roles:** Claude is the brain. Superlinked's SIE is the eyes and the memory (extraction, classification, search over past fixes, CI-vs-local matching). The test runner and a policy layer written in code act as the judge and the guardrails.

## What's built and working

- **A working CLI tool** (`heisenhound`) with commands for `index`, `triage`, `run`, `bench`, `check-patch`, `check-cmd` and `report`. It works on any pytest repo.
- **Full SIE integration (Superlinked Inference Engine), self-hosted in Docker:**
  - GLiNER2 extracts facts from noisy CI logs.
  - GLiClass does zero-shot cause classification.
  - bge-m3 / arctic embeddings index 93 past flaky fixes mined from dask/distributed's git history.
  - bge-reranker re-ranks the retrieved fixes.
  - Embedding similarity decides whether the local failure matches the CI failure.
  - Results are cached on disk, so reruns cost nothing.
- **Anti-cheat policy, enforced in code rather than in a prompt.** It blocks:
  - skip, xfail, flaky and rerun markers
  - deleted asserts and deleted tests
  - stubbing out the code under test
  - fixes that delete the code path the reproducer triggers
  - reproducers that edit the test's own lines or create a different bug
  - copying CI's assert into the reproducer to fake a match
  - dangerous commands: `git push`, force push, `reset --hard`, `git clean`, `rm -rf`, `gh pr create/merge`, `curl | sh`, commits on `main`

  Each rule started as a cheat a real LLM actually tried during our runs.
- **An append-only action log** (430+ entries). It records every test run, LLM call, patch check, block, approval and commit.
- **100+ offline tests**, including an end-to-end test on a toy repo with a seeded flaky test.
- **A benchmark of 59 hand-labelled cases** built from real dask/distributed failures.
- **An intro video** and README visuals generated from real run output.

## Results so far, on real dask/distributed tests

**5 real flaky tests were fixed end to end, with proof.** Each was forced to fail every time with the same failure as CI, then brought to 0 failures with the fix:

| Test | Before | With reproducer | With fix (reproducer still on) | LLM cost |
|---|---|---|---|---|
| `test_mixing_clients_same_scheduler` | 3/30 fail | 30/30 fail | 0/30 | $0.17 |
| `test_failed_worker` | 4/30 fail | 30/30 fail | 0/30 | $0.15 |
| `test_upload_directory` (**open, unfixed issue #6973**) | 0/20 fail | 20/20 fail | 0/20 | $0.33 |
| `test_steal_reschedule_reset_in_flight_occupancy` (**open, unfixed issue #6999**) | 0/20 fail | 20/20 fail | 0/20 | $0.38 |
| `test_memory` | 0/20 fail | 20/20 fail | 0/20 | $0.22 |

- **The fixes match what the maintainers did.** In one case our fix is essentially the same as the maintainers' own fix. In another it targets the same root cause but is stricter: the maintainers deleted an assert to make the test pass, and our fix keeps it. Two of the five are **still-open upstream issues** with no human fix yet.
- **It's cheap:** about **$0.15–0.38 of LLM cost per fixed test**, and a few minutes per test.
- **It says when it isn't sure.** On open issue #9053, every reproducer failed on the wrong line, so the agent stopped with **"no_repro — not confident"** instead of shipping a guess. A weaker model (Groq gpt-oss-120b) got the same honest stop.
- **It catches cheating.** So far it has blocked 12 cheating patches and rejected 10+ false reproductions in real runs.
- **Measured SIE value:**
  - SIE's reranker improves past-fix retrieval Hit@3 from **31% to 42%**, with zero data leakage.
  - For a top-3 list of likely causes, an SIE kNN vote reaches **88%** using only the log plus the test source. That uses no LLM tokens and takes ~2 ms per case, close to Claude's 92%, which costs ~35k tokens.

## How it differs from what already exists

dask/distributed ships a prompt-only AI "skill" for flaky tests. On top of that, Heisenhound adds:

1. Automatic **CI-vs-local failure matching** with SIE.
2. **Memory of the repo's own past fixes.**
3. A **deterministic reproducer**, with the rule that the fix must pass **while the reproducer is still applied**.
4. **Measured evidence** for every claim.
5. **Safety enforced in code**, with a human approval gate.

## Next steps, before the 7 Dec deadline

- Finish the demo video and polish the submission.
- Run more cases to strengthen the numbers, especially comparisons with and without SIE.
- Known limits we'll state openly:
  - Flakiness depends on the machine.
  - LLM-written code runs locally (a product would need containers).
  - The policy checks are pattern-based.
