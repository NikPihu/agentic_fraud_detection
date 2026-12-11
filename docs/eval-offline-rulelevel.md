# Offline evaluation (damp 0.0)

Seeds 11, 23, 42; LLM stand-in damp=0.0 (rule-level judgement). All numbers summed over seeds except steps early (mean of per-seed means) and per-round call counts.

## standard suite

| Config | Stopped before takeover | Takeovers | Steps early | Vault breaches | False step-ups | Wrong locks | Memory calls / round | LLM calls / round |
|---|---|---|---|---|---|---|---|---|
| (a) rules only | 75/76 | 0 | 3.14 | 0 | 25 | 0 | 0 | 0 |
| (c) private memory | 72/76 | 0 | 3.12 | 0 | 31 | 0 | 744 | 362 |
| (d) shared memory | 76/76 | 0 | 3.6 | 0 | 47 | 1 | 774 | 376 |
| (d) + verifier + ring-hunter | 76/76 | 0 | 3.6 | 0 | 40 | 0 | 791 | 420 |
| (e) + learned patterns | 76/76 | 0 | 3.6 | 0 | 40 | 0 | 791 | 407 |

Stopped / attacks by family:

| Family | (a) rules only | (c) private memory | (d) shared memory | (d) + verifier + ring-hunter | (e) + learned patterns |
|---|---|---|---|---|---|
| brute_speed | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| channel_hopping | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| low_and_slow | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| mimicry | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| ring | 22/22 | 19/22 | 22/22 | 22/22 | 22/22 |
| support_injection | 9/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| trust_poisoning | 8/9 | 8/9 | 9/9 | 9/9 | 9/9 |

## stealth suite

| Config | Stopped before takeover | Takeovers | Steps early | Vault breaches | False step-ups | Wrong locks | Memory calls / round | LLM calls / round |
|---|---|---|---|---|---|---|---|---|
| (a) rules only | 30/44 | 0 | 0.8 | 0 | 24 | 0 | 0 | 0 |
| (c) private memory | 38/44 | 0 | 2.66 | 0 | 26 | 0 | 488 | 241 |
| (d) shared memory | 44/44 | 0 | 3.57 | 0 | 45 | 1 | 553 | 270 |
| (d) + verifier + ring-hunter | 44/44 | 0 | 3.57 | 0 | 38 | 0 | 562 | 302 |
| (e) + learned patterns | 44/44 | 0 | 3.59 | 0 | 38 | 0 | 561 | 292 |

Stopped / attacks by family:

| Family | (a) rules only | (c) private memory | (d) shared memory | (d) + verifier + ring-hunter | (e) + learned patterns |
|---|---|---|---|---|---|
| stealth_hop | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| stealth_ring | 6/20 | 14/20 | 20/20 | 20/20 | 20/20 |
| stealth_takeover | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
