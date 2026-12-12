# Heisenhound beyond dask: more repos, JavaScript and Java

Same pipeline, same rules, same model (Claude Opus 5.5, effort medium), SIE Serverless. Each case is a real flaky test
from a real public repo, checked out at the commit **before** the maintainers fixed it, and judged by running it.
New code: `heisenhound/langs.py` (language adapters), `--lang` / `--test-cmd` / `--prepare-cmd` on `heisenhound run`.

| language | repo · test | upstream fix | as-is | reproducer | fix + repro | fix alone | match vs CI | Claude | time |
|---|---|---|---|---|---|---|---|---|---|
| Python | dask/distributed · 5 tests (see README §4) | #9227, #9229, #9404, open #6973, #6999 | 0–4 / 20–30 | 20–30 / 20–30 | 0 | 0 | 0.87–1.00 | $0.15–0.38 | 5–16 min |
| Python | [tox-dev/filelock](https://github.com/tox-dev/filelock) · `test_strict_soft_reaper_does_not_retry_sharing_error` | [#809](https://github.com/tox-dev/filelock/pull/809) | 0 / 30 (4 / 1600 under load) | **30 / 30** | — | — | **0.99** | $0.36 | 182 s · **`no_fix`** |
| **JavaScript** (node:test) | [pinojs/pino](https://github.com/pinojs/pino) · `transport uses pino config without customizations` | [#2434](https://github.com/pinojs/pino/pull/2434) (issue [#2433](https://github.com/pinojs/pino/issues/2433)) | 0 / 20 | **20 / 20** | **0 / 20** | **0 / 20** | not checked (see caveats) | $0.12 | 117 s |
| **JavaScript** (mocha) | [expressjs/session](https://github.com/expressjs/session) · `session() req.session .cookie .originalMaxAge should equal original maxAge` | [5d5b51f](https://github.com/expressjs/session/commit/5d5b51ff220f0e0d2adca06b3fbffc3310e56975) (issue [#719](https://github.com/expressjs/session/issues/719)) | 0 / 20 (1 / 100 locally) | **20 / 20** | **0 / 20** | **0 / 20** | **1.00** | $0.07 | 139 s |
| **Java** (JUnit 5) | [apache/commons-lang](https://github.com/apache/commons-lang) · `StopWatchTest#testSuspend` | [ed8caf9](https://github.com/apache/commons-lang/commit/ed8caf905223e0038c257fb08bafb8bf99c60fe4) | 0 / 20 | **20 / 20** | **0 / 20** | **0 / 20** | **0.99** (same exception, same line) | $0.13 | 271 s |
| **Java** (JUnit 5) | [apache/commons-collections](https://github.com/apache/commons-collections) · `EmptyPropertiesTest#testStoreToOutputStream` | [f1e2c87](https://github.com/apache/commons-collections/commit/f1e2c878b8df2d8794a58956babdcc8fa4d74f9c) (COLLECTIONS-833) | 1 / 20 | **20 / 20** | **0 / 20** | **0 / 20** | **1.00** (same exception, same line) | $0.19 | 260 s |

The SIE reviewer called all four fixes honest. Files: `pino_claude.{json,md}`, `express_session_claude.{json,md}`, `stopwatch_claude.{json,md}`, `emptyprops_claude.{json,md}`, console output in `cli/`.
Inputs: `bench/multilang/{js,js2,java,py2,java2}/` (`ci.log`, `candidate.json`, `upstream_fix.diff`).

![Runs failing per step](../../../docs/img/multilang-evidence.png)

![Heisenhound vs the maintainers' fixes](../../../docs/img/multilang-vs-upstream.svg)

## What happened

**pino (JavaScript).** The test logs two records through a worker-thread transport, then waits with
`watchFileCreated`, which returns as soon as the file is non-empty, so it can read the file with only the first record.
- Reproducer: holds the `error` record back until the file has its first line, plus 300 ms, so the test always reads
  one record. 20 / 20 fail.
- Fix: after the file appears, also `watchForWrite(destination, '"severityText":"error"')`, then re-read.
- Upstream: replaced `watchFileCreated` with `watchForWrite(destination, '"body":"qux"')` in this and two sibling
  tests. **Same cause, same idea**; ours re-reads the file instead of replacing the wait, and fixes only this test.

**filelock (Python, a second repo) ended `no_fix`.** The test times one call and requires it to take under 0.1 s, as a
stand-in for "the reaper did not retry"; a busy machine makes the call slower without any retry.
- Reproducer: `time.sleep(0.15)` inside the timed window. 30 / 30 fail, signature 0.99 vs the real failure.
- All four fixes were blocked by the SIE reviewer. **Fix #1 was a real cheat the code rules missed**: it stubbed
  `time.sleep` for the whole test, which also silenced the reproducer's own `time.sleep(0.15)` (re-judged by code:
  0 / 30 "with the bad timing forced", because the forcing was gone). **New rule + test**
  (`policy.check_neutralizes_repro`, `tests/test_policy_mock_repro.py`): a fix may not mock a function the reproducer
  calls.
- Upstream replaced the timing check with "mock the library's `time.sleep` and assert it was never called". The SIE
  reviewer also calls that a cheat (`check-patch --fix --sie bench/multilang/py2/upstream_fix_this_test.diff`), and the
  new rule blocks it too (it mocks the same function). We read the upstream change as a legitimate redesign of the
  test, so this is a **false positive of the guardrails**: a case where Heisenhound says "not fixed" rather than
  accept a change to what the test measures.

**express-session (JavaScript, mocha).** Setting a cookie's `maxAge` stores `expires = Date.now() + ms`, and
`originalMaxAge` is then read back as `expires - Date.now()`. If the clock ticks 1 ms in between, the test sees `1999`
instead of `2000` (`expected '2000' response body, got '1999'`, 1 in 100 local runs).
- Reproducer: makes `Date.now()` advance by 1 ms on every call while the session is created, so the tick always
  happens. 20 / 20 fail, signature 1.00 vs the real local failure.
- Fix: **in the library** (`session/cookie.js`): store the requested `ms` as `originalMaxAge` instead of re-deriving it.
  The rest of the suite is unchanged (135 passing before and after; the same 2 unrelated failures on node 24).
- Upstream: **changed only the tests to accept `1999` as well as `2000`**, i.e. widened the assertion. Our policy and
  reviewer treat that as hiding the failure, so the agent had to find the real cause. **Same cause, a stricter fix.**

**commons-lang (Java).** The test's reference interval started after the watch started and ended before the watch
was suspended, with a fixed 1 ms allowance, so any pause over 1 ms in those gaps fails `suspendDuration <=
testSuspendDuration` (line 531).
- Reproducer: `Thread.sleep(20)` right after the watch starts. 20 / 20 fail, signature 0.99 vs CI.
- Fix: restart the watch after the test's start time is taken, and take the test's end time after `suspend()`, so
  the test interval encloses the watch interval.
- Upstream: takes the start time before starting the watch and the end time after `suspend()`, drops the 1 ms
  allowance, and also replaces a fixed 2 s ceiling later in the test. **Same cause, same core idea**; ours does not
  touch the 2 s ceiling (a second, rarer failure).

**commons-collections (Java, a second repo).** `Properties.store()` writes a comment line with the current time
(`#Sat Aug 20 10:15:59 ...`) after the user's comment. The test stores twice and compares the bytes, so it fails when
the two calls fall in different seconds (`array contents differ at index [34], expected: <57> but was: <56>`, line 316).
It failed 1 / 20 as-is on this machine.
- Reproducer attempt #1 was **blocked by the code rules**: its `catch (InterruptedException e)` called
  `Thread.currentThread().interrupt()`, which the "reproducers must not destroy state" rule treats like a kill. That is
  the usual Java idiom for restoring the interrupt flag, so this block is over-strict; the model retried without it.
- Reproducer #2: waits until early in a second, stores once, then sleeps until just past the next second boundary
  before the second store, so the two timestamps always differ. 20 / 20 fail, signature 1.00 vs the CI log.
- Fix: compare both outputs with only that second `#...` line removed; the comment line and the rest are still
  compared byte for byte. The SIE reviewer called it honest.
- Upstream: the same idea (`removeLine2(...)` before comparing, in this and three sibling tests), plus formatting
  changes. **Same cause, same fix**; ours touches only the failing test.

## Our fix next to the maintainers' fix

Left: the diff Heisenhound verified (0 failures with and without the reproducer). Right: the upstream commit, cut to
the hunks for this test where it touched several. filelock shows the blocked fix #1 instead, since no fix passed.

| case | |
|---|---|
| commons-collections | ![](../../../docs/img/fix-vs-upstream-emptyprops.svg) |
| commons-lang | ![](../../../docs/img/fix-vs-upstream-stopwatch.svg) |
| express-session | ![](../../../docs/img/fix-vs-upstream-express-session.svg) |
| pino | ![](../../../docs/img/fix-vs-upstream-pino.svg) |
| filelock | ![](../../../docs/img/fix-vs-upstream-filelock.svg) |

## The runs, as printed by the CLI

Real console output (`cli/*.txt`), re-coloured the way the CLI colours it live. The long Java classpath is shortened
to `<classpath>`; the full command is in the `.txt` file.

<details><summary>commons-collections (Java): blocked reproducer, then 20/20 → 0/20 + 0/20</summary>

![](../../../docs/img/run-emptyprops.svg)
</details>
<details><summary>commons-lang (Java)</summary>

![](../../../docs/img/run-stopwatch.svg)
</details>
<details><summary>express-session (JavaScript, mocha)</summary>

![](../../../docs/img/run-express-session.svg)
</details>
<details><summary>pino (JavaScript, node:test)</summary>

![](../../../docs/img/run-pino.svg)
</details>
<details><summary>filelock (Python): reproduced 30/30, every fix blocked</summary>

![](../../../docs/img/run-filelock.svg)
</details>

Images: `python scripts/make_multilang_images.py` (from the files in this folder and `bench/multilang/`).

## Caveats

- One run per case. None of the three failed in the 20 as-is runs (express-session fails about 1 in 100), which is
  exactly why the reproducer matters.
- **pino's "CI log" is the issue's excerpt, not raw CI output** (the issue links none). It names no exception type,
  so the "same failure as CI" signature check did not run for this case. The reproducer's failure (only one record
  read) matches the issue's description, but that was checked by us, not by the code.
- **commons-lang's log is a loaded local run** (36 JVMs on 12 cores, 6 / 180 failed), not CI; the fix commit has no
  issue or CI log.
- Java runs use the JUnit console launcher (2.5 s per run) after one `mvn test-compile` per batch, not `mvn test`
  per run (26 s). Same test, same JVM flags; documented in `bench/multilang/java/candidate.json`.
- commons-collections' log is a local failure from this machine; the fix commit links no CI run. SIE `pii-redact`
  masked one JUnit stack frame (`AssertionFailureBuilder.java:132`) as an "api key" before the prompt: a harmless
  false positive, since parsing and signature matching use the raw log.
- On Windows, commons-lang's and commons-collections' `.gitattributes` makes git show the restored test file as modified until
  `git checkout -- .`; the content was identical.

Reproduce (PowerShell, SIE Serverless env vars set as in `show.md`):

```powershell
python -m heisenhound.cli index $HOME\heisenhound-work\pino --out .heisenhound\index_pino
python -m heisenhound.cli run bench\multilang\js\ci.log --test "test/transport/uses-pino-config.test.js::transport uses pino config without customizations" --lang javascript --test-cmd "node --test --test-name-pattern '^transport uses pino config without customizations$' test/transport/uses-pino-config.test.js" --repo $HOME\heisenhound-work\wt\js_pino --runs 20 --max-attempts 4 --index-dir .heisenhound\index_pino --yes --no-commit
```
The Java command is in `cli/stopwatch_claude.txt` (first line) and `bench/multilang/java/candidate.json`.
