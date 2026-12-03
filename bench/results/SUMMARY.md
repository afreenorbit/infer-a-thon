# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 27% | 35% | 618.1 | 0 |
| SIE kNN (RealSIE) | 26 | 27% | 65% | 1.3 | 0 |
| keyword baseline | 26 | 31% | 62% | 1.1 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 31% | 88% | 1.5 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 69% | 1.6 | 0 |
| LLM raw-log (claude-opus-5-5) | 26 | 38% | 38% | 2461.5 | 18166 |
| LLM log+test source, ranked (claude-opus-5-5) | 26 | 42% | 92% | 2823.3 | 34733 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |

## 10c. Past-fix retrieval (no leakage: only ancestors of the pre-fix commit)

| retrieval | n | Hit@3 (same test file / touched file) | leaks |
|---|---|---|---|
| dense | 26 | 31% | 0 |
| dense+rerank | 26 | 42% | 0 |
