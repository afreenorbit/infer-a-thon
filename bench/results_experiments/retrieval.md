| query | method | Hit@1 | Hit@3 | Hit@5 | MRR@10 |
|---|---|---|---|---|---|
| log (n=22) | BM25 (no SIE) | 23% | 50% | 59% | 0.40 |
| log (n=22) | SIE dense | 32% | 45% | 55% | 0.40 |
| log (n=22) | SIE dense + rerank | 32% | 50% | 64% | 0.44 |
| log (n=22) | BM25+SIE dense (RRF) | 18% | 50% | 55% | 0.35 |
| log (n=22) | BM25+SIE dense (RRF) + SIE rerank | 32% | 59% | 68% | 0.47 |
| log (n=22) | BM25 + SIE rerank | 27% | 59% | 68% | 0.47 |
| log+source (n=22) | BM25 (no SIE) | 41% | 55% | 64% | 0.51 |
| log+source (n=22) | SIE dense | 27% | 50% | 64% | 0.44 |
| log+source (n=22) | SIE dense + rerank | 23% | 64% | 73% | 0.45 |
| log+source (n=22) | BM25+SIE dense (RRF) | 32% | 55% | 59% | 0.46 |
| log+source (n=22) | BM25+SIE dense (RRF) + SIE rerank | 27% | 64% | 64% | 0.46 |
| log+source (n=22) | BM25 + SIE rerank | 27% | 59% | 59% | 0.45 |
