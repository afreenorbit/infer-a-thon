# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 28 | 0% | 36% | 47.1 | 0 |
| SIE kNN (RealSIE) | 28 | 32% | 71% | 0.0 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 28 | 36% | 82% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 28 | 0% | 82% | 0.0 | 0 |
| keyword baseline | 28 | 21% | 36% | 1.4 | 0 |
| SIE kNN log+test source (RealSIE) | 28 | 39% | 68% | 0.1 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 28 | 39% | 82% | 0.1 | 0 |
| SIE kNN log+source + keywords (fusion) | 28 | 39% | 75% | 1.7 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 46% | 1195.3 | 12007 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 28 | 39% | 86% | 1310.1 | 12447 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 28 | 25% | 75% | 1313.4 | 10635 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 28 | 39% | 93% | 1526.2 | 23714 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 28 | 36% | 93% | 1502.4 | 21909 |
| SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source (Qwen/Qwen3.8-27B-FP8) | 28 | 50% | 89% | 1498.3 | 25695 |
| SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 93% | 0.1 | 0 |
| LLM log+test source, ranked, decisive, no shortlist (Qwen/Qwen3.8-27B-FP8) | 28 | 32% | 93% | 1519.0 | 27498 |
| SIE hub kNN m=5 + independent decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 32% | 86% | 0.2 | 0 |
| SIE hub kNN m=5 + LLM ranked (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 89% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 28 | 46% | 89% | 0.1 | 0 |
| SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) (Qwen/Qwen3.8-27B-FP8) | 28 | 50% | 93% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords (RRF 1:1:0.35) (Qwen/Qwen3.8-27B-FP8) | 28 | 57% | 89% | 1.9 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords only on disagreement (Qwen/Qwen3.8-27B-FP8) | 28 | 57% | 89% | 1.4 | 0 |
| always `environment` (majority) | 28 | 29% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 28/28, LLM rows on, shortlist from log+test source kNN.
