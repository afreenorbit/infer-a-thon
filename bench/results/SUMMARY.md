# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.5 | 0 |
| SIE kNN (RealSIE) | 26 | 35% | 69% | 0.3 | 0 |
| keyword baseline | 26 | 27% | 62% | 0.5 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 38% | 77% | 0.5 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 46% | 69% | 0.7 | 0 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)

| retrieval | n | Hit@3 (same test file / touched file) | leaks |
|---|---|---|---|
| dense | 26 | 31% | 0 |
| dense+rerank | 26 | 42% | 0 |
