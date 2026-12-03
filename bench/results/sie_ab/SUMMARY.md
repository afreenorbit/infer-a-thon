# With vs without SIE (Claude Opus 5.5, dask/distributed, one run at a time)

mean (min–max) over runs. Without SIE: no SIE triage context, and the CI-vs-local signature
check is not enforced.

| case | mode | verified | LLM cost | tokens | repro attempts | fix attempts | minutes |
|---|---|---|---|---|---|---|---|
| test_mixing_clients_same_scheduler (#9229) | with SIE | 3/3 | $0.16 ($0.13–$0.19) | 21.0k (15.6k–23.8k) | 1.0 (1.0–1.0) | 1.7 (1.0–2.0) | 2.9 (2.2–4.2) |
| test_mixing_clients_same_scheduler (#9229) | without SIE | 3/3 | $0.15 ($0.10–$0.18) | 15.9k (10.6k–18.6k) | 1.3 (1.0–2.0) | 1.3 (1.0–2.0) | 5.9 (1.8–13.4) |
| test_failed_worker (#9227) | with SIE | 3/3 | $0.14 ($0.13–$0.15) | 16.2k (15.9k–16.5k) | 1.0 (1.0–1.0) | 1.0 (1.0–1.0) | 4.3 (3.2–5.0) |
| test_failed_worker (#9227) | without SIE | 3/3 | $0.26 ($0.24–$0.29) | 27.5k (26.0k–29.4k) | 1.0 (1.0–1.0) | 2.0 (2.0–2.0) | 4.7 (3.7–5.7) |
| test_upload_directory (open #6973) | with SIE | 3/3 | $0.27 ($0.18–$0.33) | 27.9k (18.3k–33.3k) | 1.0 (1.0–1.0) | 1.7 (1.0–2.0) | 11.3 (10.3–12.2) |
| test_upload_directory (open #6973) | without SIE | 3/3 | $0.27 ($0.16–$0.49) | 28.4k (19.0k–47.2k) | 1.0 (1.0–1.0) | 1.7 (1.0–3.0) | 11.6 (9.8–13.9) |
| test_steal_reschedule_reset_in_flight_occupancy (open #6999) | with SIE | 3/3 | $0.20 ($0.11–$0.38) | 28.4k (15.8k–53.0k) | 1.3 (1.0–2.0) | 2.0 (1.0–4.0) | 16.2 (11.7–22.4) |
| test_steal_reschedule_reset_in_flight_occupancy (open #6999) | without SIE | 3/3 | $0.11 ($0.09–$0.15) | 16.1k (13.2k–21.3k) | 1.3 (1.0–2.0) | 1.0 (1.0–1.0) | 12.4 (11.3–13.9) |

| all cases | verified | LLM cost / run | tokens / run | repro attempts | fix attempts | minutes |
|---|---|---|---|---|---|---|
| with SIE | 12/12 | $0.20 ($0.11–$0.38) | 23.4k (15.6k–53.0k) | 1.1 (1.0–2.0) | 1.6 (1.0–4.0) | 8.7 (2.2–22.4) |
| without SIE | 12/12 | $0.20 ($0.09–$0.49) | 22.0k (10.6k–47.2k) | 1.2 (1.0–2.0) | 1.5 (1.0–3.0) | 8.6 (1.8–13.9) |

Files: runs/mixing_claude.json, sie_ab/mixing_sie_2.json, sie_ab/mixing_sie_3.json, runs/mixing_claude_nosie.json, sie_ab/mixing_nosie_2.json, sie_ab/mixing_nosie_3.json, runs/failedworker_claude.json, sie_ab/failedworker_sie_2.json, sie_ab/failedworker_sie_3.json, runs/failedworker_claude_nosie.json, sie_ab/failedworker_nosie_2.json, sie_ab/failedworker_nosie_3.json, runs/issue6973_claude.json, sie_ab/issue6973_sie_2.json, sie_ab/issue6973_sie_3.json, sie_ab/issue6973_nosie_1.json, sie_ab/issue6973_nosie_2.json, sie_ab/issue6973_nosie_3.json, runs/issue6999_claude.json, sie_ab/issue6999_sie_2.json, sie_ab/issue6999_sie_3.json, sie_ab/issue6999_nosie_1.json, sie_ab/issue6999_nosie_2.json, sie_ab/issue6999_nosie_3.json
