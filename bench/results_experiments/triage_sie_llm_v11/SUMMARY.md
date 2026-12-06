# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 28 | 0% | 36% | 0.4 | 0 |
| SIE kNN (RealSIE) | 28 | 32% | 71% | 0.0 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 28 | 36% | 82% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 28 | 0% | 82% | 0.0 | 0 |
| keyword baseline | 28 | 21% | 36% | 1.1 | 0 |
| SIE kNN log+test source (RealSIE) | 28 | 39% | 68% | 0.0 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 28 | 39% | 82% | 0.1 | 0 |
| SIE kNN log+source + keywords (fusion) | 28 | 39% | 75% | 1.3 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 28 | 43% | 43% | 1291.9 | 12007 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 28 | 29% | 86% | 1420.9 | 12445 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 28 | 32% | 75% | 1415.6 | 10635 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 28 | 36% | 93% | 1644.3 | 23715 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 28 | 32% | 86% | 1600.4 | 21914 |
| SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source (Qwen/Qwen3.8-27B-FP8) | 28 | 54% | 89% | 1534.0 | 25697 |
| SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 89% | 0.1 | 0 |
| LLM log+test source, ranked, decisive, no shortlist (Qwen/Qwen3.8-27B-FP8) | 28 | 36% | 93% | 1570.2 | 27500 |
| SIE hub kNN m=5 + independent decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 36% | 86% | 0.2 | 0 |
| SIE hub kNN m=5 + LLM ranked (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 89% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 43% | 86% | 0.1 | 0 |
| SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) (Qwen/Qwen3.8-27B-FP8) | 28 | 50% | 89% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords (RRF 1:1:0.35) (Qwen/Qwen3.8-27B-FP8) | 28 | 54% | 86% | 2.0 | 0 |
| SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked + keywords (RRF 2:1:1:0.35) (Qwen/Qwen3.8-27B-FP8) | 28 | 54% | 89% | 2.0 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords only on disagreement (Qwen/Qwen3.8-27B-FP8) | 28 | 54% | 86% | 1.5 | 0 |
| always `environment` (majority) | 28 | 29% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 28/28, LLM rows on, shortlist from log+test source kNN.
