# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.5 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.0 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 26 | 38% | 85% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 26 | 0% | 85% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.4 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 73% | 0.0 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 26 | 46% | 85% | 0.1 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 1.5 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 26 | 27% | 27% | 1287.3 | 11351 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 81% | 1384.1 | 11757 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 26 | 27% | 77% | 1384.7 | 10080 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 26 | 35% | 92% | 1614.8 | 22396 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 38% | 92% | 1591.0 | 20726 |
| SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 46% | 92% | 1562.9 | 24236 |
| SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 46% | 92% | 0.2 | 0 |
| LLM log+test source, ranked, decisive, no shortlist (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 92% | 1583.1 | 25912 |
| SIE hub kNN m=5 + independent decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 42% | 92% | 0.2 | 0 |
| SIE hub kNN m=5 + LLM ranked (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 50% | 92% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 54% | 96% | 0.1 | 0 |
| SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) (Qwen/Qwen3.8-27B-FP8) | 26 | 54% | 92% | 0.2 | 0 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 26/26, LLM rows on, shortlist from log+test source kNN.
