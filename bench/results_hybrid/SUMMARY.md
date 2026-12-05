# Heisenhound benchmark summary

## 10b. Cause classification (top-k accuracy vs hand labels)

| classifier | n | top-1 | top-3 | ms / case | LLM tokens |
|---|---|---|---|---|---|
| SIE (RealSIE) | 26 | 0% | 31% | 0.8 | 0 |
| SIE kNN (RealSIE) | 26 | 38% | 69% | 0.0 | 0 |
| keyword baseline | 26 | 19% | 35% | 1.7 | 0 |
| SIE kNN log+test source (RealSIE) | 26 | 35% | 77% | 0.0 | 0 |
| SIE kNN log+source + keywords (fusion) | 26 | 35% | 77% | 1.9 | 0 |
| LLM raw-log (claude-opus-5-5) | 26 | 35% | 35% | 2489.3 | 18014 |
| LLM log+test source, ranked (claude-opus-5-5) | 26 | 50% | 88% | 2598.5 | 34153 |
| LLM ranked, key lines only, no SIE (claude-opus-5-5) | 26 | 38% | 85% | 2246.5 | 18124 |
| SIE kNN shortlist -> LLM, key lines only (claude-opus-5-5) | 26 | 42% | 88% | 2327.2 | 15678 |
| SIE kNN shortlist -> LLM, log + test source (claude-opus-5-5) | 26 | 46% | 92% | 2922.0 | 32088 |
| always `environment` (majority) | 26 | 31% | — | 0 | 0 |
