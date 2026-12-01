# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 21 | 29% | 38% | 3765.7 | 0 |
| keyword baseline | 21 | 33% | 62% | 0.7 | 0 |
| LLM raw-log (openai/gpt-oss-120b) | 21 | 38% | 38% | 1196.5 | 11456 |
| always `environment` (majority) | 21 | 33% | — | 0 | 0 |

## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)

| retrieval | n | Hit@3 (same test file / touched file) | leaks |
|---|---|---|---|
| dense | 21 | 24% | 0 |
| dense+rerank | 21 | 38% | 0 |
