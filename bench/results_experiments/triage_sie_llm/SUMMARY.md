# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.8 | 0 |
| SIE kNN (RealSIE) | 26 | 38% | 69% | 0.1 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.5 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 77% | 0.0 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 2.3 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 31% | 1409.4 | 11167 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 1669.6 | 22212 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 26 | 27% | 81% | 1524.7 | 11573 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 85% | 1522.6 | 9889 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 42% | 92% | 1945.7 | 20540 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |
