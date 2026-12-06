# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.4 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.0 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 26 | 38% | 85% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 26 | 0% | 85% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.4 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 73% | 0.1 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 26 | 46% | 85% | 0.2 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 1.7 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 26 | 38% | 38% | 1303.2 | 11355 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 26 | 27% | 81% | 1379.6 | 11760 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 26 | 23% | 77% | 1395.2 | 10077 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 1651.0 | 22400 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 1596.8 | 20724 |
| SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 42% | 88% | 1637.7 | 24235 |
| SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 50% | 92% | 0.2 | 0 |
| LLM log+test source, ranked, decisive, no shortlist (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 1604.3 | 25914 |
| SIE hub kNN m=5 + independent decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 42% | 92% | 0.2 | 0 |
| SIE hub kNN m=5 + LLM ranked (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 50% | 92% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 54% | 96% | 0.2 | 0 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 26/26, LLM rows on, shortlist from log+test source kNN.
