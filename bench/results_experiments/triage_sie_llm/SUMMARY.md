# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 1.4 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.1 | 0 |
| label prior (leave-one-out, no SIE) | 26 | 0% | 85% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.7 | 0 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |
