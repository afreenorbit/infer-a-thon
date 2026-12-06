# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.4 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.0 | 0 |
| SIE kNN, hub-corrected m=5 (RealSIE) | 26 | 38% | 85% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 26 | 0% | 85% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.5 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 73% | 0.1 | 0 |
| SIE kNN log+test source, hub-corrected m=5 (RealSIE) | 26 | 46% | 85% | 0.1 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 1.6 | 0 |
| LLM raw-log (Qwen/Qwen3.8-27B-FP8) | 26 | 38% | 38% | 1316.2 | 11353 |
| LLM ranked, key lines only, no SIE (Qwen/Qwen3.8-27B-FP8) | 26 | 23% | 88% | 1364.4 | 11758 |
| SIE kNN shortlist -> LLM, key lines only (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 77% | 1398.8 | 10083 |
| LLM log+test source, ranked (Qwen/Qwen3.8-27B-FP8) | 26 | 31% | 92% | 1516.8 | 22399 |
| SIE kNN shortlist -> LLM, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 38% | 92% | 1511.1 | 20725 |
| SIE hub kNN m=5 shortlist -> LLM, decisive, log + test source (Qwen/Qwen3.8-27B-FP8) | 26 | 46% | 92% | 1544.6 | 24237 |
| SIE hub kNN m=5 + decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 50% | 92% | 0.1 | 0 |
| LLM log+test source, ranked, decisive, no shortlist (Qwen/Qwen3.8-27B-FP8) | 26 | 38% | 88% | 1517.5 | 25911 |
| SIE hub kNN m=5 + independent decisive LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 42% | 92% | 0.1 | 0 |
| SIE hub kNN m=5 + LLM ranked (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 50% | 92% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM (RRF 1:1, reuses its answers) (Qwen/Qwen3.8-27B-FP8) | 26 | 54% | 96% | 0.1 | 0 |
| SIE hub kNN m=5 x2 + kNN-shortlist LLM + LLM ranked (RRF, balanced) (Qwen/Qwen3.8-27B-FP8) | 26 | 54% | 92% | 0.1 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords (RRF 1:1:0.35) (Qwen/Qwen3.8-27B-FP8) | 26 | 58% | 96% | 1.5 | 0 |
| SIE hub kNN m=5 + kNN-shortlist LLM + keywords only on disagreement (Qwen/Qwen3.8-27B-FP8) | 26 | 58% | 96% | 1.0 | 0 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

Run: SIE `RealSIE` (BAAI/bge-m3), repo `C:\Users\achsa\AppData\Local\Temp\hh_distributed` found, test source 26/26, LLM rows on, shortlist from log+test source kNN.
