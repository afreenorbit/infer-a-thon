# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 27% | 35% | 1564.2 | 0 |
| SIE kNN (RealSIE) | 26 | 27% | 65% | 5.1 | 0 |
| keyword baseline | 26 | 31% | 62% | 1.0 | 0 |
| LLM raw-log (claude-opus-5-5) | 26 | 35% | 35% | 2282.8 | 17530 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)

| retrieval | n | Hit@3 (same test file / touched file) | leaks |
|---|---|---|---|
| dense | 26 | 31% | 0 |
| dense+rerank | 26 | 42% | 0 |
