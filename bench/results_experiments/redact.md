| method | secrets removed | aws key | bearer token | custom api key | db url password | email | github token | person name | slack webhook | exception kept | test name kept | error line kept |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| regex (no SIE) | 60/78 | 8/8 | 8/8 | 0/11 | 11/11 | 11/11 | 12/12 | 0/7 | 10/10 | 26/26 | 26/26 | 26/26 |
| SIE pii-redact | 53/78 | 7/8 | 5/8 | 7/11 | 3/11 | 11/11 | 12/12 | 7/7 | 1/10 | 26/26 | 26/26 | 26/26 |
| regex + SIE | 74/78 | 8/8 | 8/8 | 7/11 | 11/11 | 11/11 | 12/12 | 7/7 | 10/10 | 26/26 | 26/26 | 26/26 |
