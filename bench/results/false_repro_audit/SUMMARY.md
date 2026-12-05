# False-reproduction audit

Population: every recorded LLM reproducer attempt on dask/distributed that failed >= 90% of its runs, so an agent **without** the CI-vs-local check would have accepted it. Hand labels by exception, failing line and value side; see `scripts/false_repro_audit.py`.

- Attempts an unchecked agent would accept: **37**
- Of those, **the wrong bug: 9 (24%)**; the same bug as CI: 27; mixed (CI's failure plus another one): 1
- Wrong-bug attempts blocked by the current SIE check: **9 of 9**
- Mixed attempts blocked by the current check (min match fraction 60%; before the fraction rule it was accepted): **1 of 1**
- Right-bug attempts blocked by mistake: **0 of 27**
- Of the 9, 4 are not cases the rules were written for (invented-API exceptions); the check caught 4 of them. The other 5 are the #9053 and `test_memory` cases that led to the same-line and same-side rules, so they are a regression check, not an independent test.

| model | attempts accepted without the check | of which the wrong bug |
|---|---|---|
| claude | 32 | 5 (16%) |
| groq | 5 | 4 (80%) |

## Which part of the check blocked them

- different exception: 4
- different failing line: 3
- raised by reproducer code: 1
- value on the other side: 1

**Honest reading:** every wrong-bug attempt was stopped by the structured comparison of the parsed failures (exception, failing line, value side, tag), none by the SIE embedding-similarity gate. The embedding gate (threshold 0.75) passed all 27 right-bug attempts that reached it (similarity min 0.76, median 0.93), but this audit cannot show that it adds anything: no wrong attempt got that far. The blocking power measured here comes from comparing the parsed failures (plain regex parsing, no SIE call); SIE enters only through the similarity gate. In `--no-sie` mode the whole check is switched off, which is why the with/without-SIE runs differ.

Attempts are not independent: the same case was run several times, so read the counts as a tally, not a rate.

## The wrong-bug attempts

| run | attempt | why it is a different bug | blocked by |
|---|---|---|---|
| `runs/issue9053_claude.json` | 1 | fails on `assert len(computations) == 1`; CI failed on `assert len(code) == 1` (same message, different assert) | different failing line |
| `runs/issue9053_claude_strict.json` | 1 | fails on `assert len(computations) == 1`, CI on `assert len(code) == 1` | different failing line |
| `runs/issue9053_claude_strict.json` | 3 | fails on `assert len(computations) == 1`, CI on `assert len(code) == 1` | different failing line |
| `runs/issue9053_claude_strict.json` | 4 | the failing assert is CI's own `assert len(code) == 1` copied into the reproducer: failure raised by reproducer code | raised by reproducer code |
| `runs/memory_claude_false_repro.json` | 1 | reads unmanaged_recent = 0 B (< 150 MiB); CI read 171.7 MiB (> 170 MiB): opposite side of the range | value on the other side |
| `runs/mixing_clients_groq.json` | 1 | AttributeError: Client has no attribute `_submit` (invented API); CI: FutureCancelledError | different exception |
| `runs/mixing_clients_groq.json` | 2 | AttributeError: Scheduler has no attribute `handle_task` (invented API); CI: FutureCancelledError | different exception |
| `sie_ab_groq/issue6973_sie_1.json` | 3 | AttributeError: Worker has no attribute `restart` (invented API); CI: KeyError | different exception |
| `sie_ab_groq/mixing_nosie_1.json` | 2 | AttributeError: `time.sleep` is a builtin without `.sleep` (invented API); CI: FutureCancelledError | different exception |

## Mixed attempts (not counted as wrong)

- `sie_ab_groq/memory_sie_1.json` attempt 3: 2 sampled failures: `unmanaged_recent` out of range (CI's failure) and `spilled` out of range (not CI's). The check accepts when any sampled failure matches CI.
