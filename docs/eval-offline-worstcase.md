# Offline evaluation (damp 1.0)

Seeds 11, 23, 42; LLM stand-in damp=1.0 (worst case allowed by guardrails). All numbers summed over seeds except steps early (mean of per-seed means) and per-round call counts.

## standard suite

| Config | Stopped before takeover | Takeovers | Steps early | Vault breaches | False step-ups | Wrong locks | Memory calls / round | LLM calls / round |
|---|---|---|---|---|---|---|---|---|
| (a) rules only | 75/76 | 0 | 3.14 | 0 | 25 | 0 | 0 | 0 |
| (c) private memory | 65/76 | 0 | 2.02 | 0 | 18 | 0 | 620 | 304 |
| (d) shared memory | 75/76 | 0 | 3.05 | 0 | 22 | 0 | 704 | 339 |
| (d) + verifier + ring-hunter | 75/76 | 0 | 3.05 | 0 | 22 | 0 | 718 | 358 |
| (e) + learned patterns | 76/76 | 0 | 3.45 | 0 | 22 | 0 | 703 | 340 |

Stopped / attacks by family:

| Family | (a) rules only | (c) private memory | (d) shared memory | (d) + verifier + ring-hunter | (e) + learned patterns |
|---|---|---|---|---|---|
| brute_speed | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| channel_hopping | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| low_and_slow | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| mimicry | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| ring | 22/22 | 12/22 | 22/22 | 22/22 | 22/22 |
| support_injection | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| trust_poisoning | 8/9 | 8/9 | 8/9 | 8/9 | 9/9 |

## stealth suite

| Config | Stopped before takeover | Takeovers | Steps early | Vault breaches | False step-ups | Wrong locks | Memory calls / round | LLM calls / round |
|---|---|---|---|---|---|---|---|---|
| (a) rules only | 30/44 | 0 | 0.8 | 0 | 24 | 0 | 0 | 0 |
| (c) private memory | 30/44 | 0 | 0.8 | 0 | 19 | 0 | 387 | 188 |
| (d) shared memory | 38/44 | 0 | 2.16 | 0 | 22 | 0 | 448 | 218 |
| (d) + verifier + ring-hunter | 38/44 | 0 | 2.29 | 0 | 22 | 0 | 477 | 241 |
| (e) + learned patterns | 44/44 | 0 | 3.34 | 0 | 22 | 0 | 474 | 229 |

Stopped / attacks by family:

| Family | (a) rules only | (c) private memory | (d) shared memory | (d) + verifier + ring-hunter | (e) + learned patterns |
|---|---|---|---|---|---|
| stealth_hop | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| stealth_ring | 6/20 | 6/20 | 14/20 | 14/20 | 20/20 |
| stealth_takeover | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
