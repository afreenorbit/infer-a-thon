# 🐕‍🦺 Heisenhound

- **Workflow:** Maintainers of large async Python projects (dask/distributed has ~150 commits mentioning "flaky") read red CI runs by hand, guess whether a failure is a flake, try to reproduce it locally with `pytest --count`, and fix it. It takes hours per test.
- **Input:** A raw GitHub Actions / pytest log of a failed run (plus the repo at that commit).
- **Action:** A labelled diagnosis (cause + extracted facts + similar past fixes), a reproducer patch that forces the failure, and a fix patch — committed to a work branch only after human approval.
- **Proof:** Test fails ≥27/30 runs with the reproducer (same error signature as CI), then passes 30/30 with the fix **while the reproducer is still applied**, and 30/30 without it.

> *A Heisenbug disappears the moment you look at it. Heisenhound pins it down, makes it fail on
> demand, fixes it, and brings back the numbers.*

🚧 Work in progress — see [AGENTS.md](AGENTS.md) for the current status of each phase.
