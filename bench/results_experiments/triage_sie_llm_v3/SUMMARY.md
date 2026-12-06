# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 1.3 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.1 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 26 | 38% | 85% | 0.4 | 0 |
| label prior (leave-one-out, no SIE) | 26 | 0% | 85% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 3.4 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 73% | 0.1 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 26 | 46% | 85% | 0.4 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 4.5 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 35% | 1989.6 | 11355 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 26 | 23% | 81% | 2077.0 | 11756 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 26 | 27% | 77% | 2082.5 | 10082 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 2372.4 | 22398 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 2124.6 | 20726 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 26/26, LLM rows on, shortlist from log+test source kNN.
