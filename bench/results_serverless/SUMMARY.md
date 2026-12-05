# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 363.8 | 0 |
| SIE kNN (RealSIE) | 26 | 38% | 69% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 3.0 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 77% | 0.0 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 2.9 | 0 |
| LLM raw-log (claude-opus-5-5) | 26 | 31% | 31% | 2533.7 | 17868 |
| LLM log+test source, ranked (claude-opus-5-5) | 26 | 50% | 92% | 2960.7 | 34319 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)

| retrieval | n | Hit@3 (same test file / touched file) | leaks |
|---|---|---|---|
| dense | 26 | 38% | 0 |
| dense+rerank | 26 | 42% | 0 |
