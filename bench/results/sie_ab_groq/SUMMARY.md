# With vs without SIE, weaker model (Groq gpt-oss-120b), one run each, one at a time

SIE side on SIE Serverless (bge-m3 index, Qwen3-Reranker-0.6B, gliclass-instruct-large). Without SIE: no SIE
triage context and the CI-vs-local signature check is not enforced. Reproduce: `scripts/sie_ab_groq.ps1`.
Groq cost is not tracked by the client (free tier), so tokens are shown instead.

| case | mode | status | attempts (r = reproduce, f = fix) | tokens | seconds |
|---|---|---|---|---|---|
| test_mixing_clients_same_scheduler | with SIE | `no_repro` | r: blocked, blocked, not_failing, blocked | 21.7k | 104 |
| test_mixing_clients_same_scheduler | without SIE | `no_fix` | r: blocked, **accepted**; f: still_failing × 4 | 29.7k | 220 |
| test_failed_worker | with SIE | `no_repro` | r: not_failing, blocked, not_failing, blocked | 18.6k | 96 |
| test_failed_worker | without SIE | `no_repro` | r: not_failing, blocked, not_failing, apply_failed | 20.1k | 149 |
| test_upload_directory (#6973) | with SIE | `no_repro` | r: blocked, blocked, **wrong_signature**, not_failing | 23.0k | 438 |
| test_upload_directory (#6973) | without SIE | `no_repro` | r: blocked, not_failing, blocked, not_failing | 21.5k | 349 |
| test_memory (pre #9404) | with SIE | `error` (LLM HTTP 413) | r: blocked, blocked, **accepted** (sig 0.98); f: apply_failed, apply_failed, llm_error | 39.9k | 744 |
| test_memory (pre #9404) | without SIE | `no_repro` | r: blocked, blocked, not_failing, blocked | 21.1k | 604 |

**Verified fixes: 0/4 with SIE, 0/4 without.** The weaker model never produced a verified fix, with or without
SIE, so SIE did not raise the success rate.

**What differed.** Without SIE the agent accepted a bogus reproducer on `test_mixing_clients_same_scheduler`:
it fails 30/30, but with `AttributeError: 'builtin_function_or_method' object has no attribute 'sleep'` (an
invented API) while CI failed with `FutureCancelledError`. It then spent 4 fix attempts and ended `no_fix`,
which reads as "reproduced the bug, could not fix it". With SIE the same kind of reproducer was never
accepted and the run ended `no_repro: not confident`. On #6973 the SIE check also rejected one reproducer
for a wrong signature.

On `test_memory` the SIE run got furthest: Groq produced a reproducer that passed the check (similarity 0.98), then
its three fix attempts failed (two unappliable patches, then the request hit Groq's size limit, HTTP 413), so the run ended
`error` instead of `no_fix`. The no-SIE run never got a reproducer. One run per cell, so this may be noise: the same model
could land a reproducer in either mode on another try.

That accepted reproducer is also the one the false-reproduction audit flags as **mixed**: of its 2 sampled failures, one is
CI's (`unmanaged_recent` out of range) and one is a different bound (`spilled`). See `../false_repro_audit/SUMMARY.md`.

**Not completed.** `test_steal_reschedule_reset_in_flight_occupancy` (#6999) with SIE was stopped after 100 minutes: Groq's
reproducer made the 20 repro runs hang for 300 s each. A second repetition of the other cases stalled on a Groq call after
26 minutes and was stopped. No result from either was kept (the #6999 console log is in `cli/issue6999_sie_1.txt`).

n = 1 run per cell, so this shows behaviour, not a rate.