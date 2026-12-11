# Live run: full system on Meko + gpt-oss-120b (seed 11, stealth suite)

`python -m nemesis run --seed 11 --suite stealth --memory meko --llm converse --patterns meko --max-llm-calls 450 --max-meko-calls 900`

Seed 11 was never used for learning. The 10 vetted patterns were learned from seed 7, pushed to `rta-patterns`,
promoted into its knowledge base, and **loaded back from Meko** at the start of this run. Playbooks came from
`rta-playbooks` via hybrid knowledge-base search.

| | Result |
|---|---|
| Attacks stopped before takeover | 12 / 15 (the other 3 are ring decoy accounts that never cash out) |
| Takeovers / vault breached | **0 / no** (the vault attack was blocked at the contact change, step 4) |
| Mean steps early | 2.83 (stopped at steps 2–5; 9 of 12 at step 3 or earlier) |
| Learned-pattern hits | 7, each with a playbook passage cited from Meko |
| Legit false step-ups / wrong locks | 20 / **6** (see below) |
| LLM calls / repairs / fallbacks | 287 / 5 / 0 |
| Tokens / cost | 222K in, 61K out, about $0.07 |
| Meko calls / failures | 619 (267 searches, 1 pattern load, 1 playbook search) / 0 |
| Wall time | 26 min |

## A trace with a learned pattern (acct-083, stealth takeover, stopped at step 3)

- Event: new device enrolled from a network the customer never used, minutes after a login from that device.
- Pattern: `pat-cd7c64f2` (learned from mimicry in seed 7) matched 2 of 3 steps:
  `login_success[unknown_device,unknown_ip] > new_device[unknown_ip] > …`, next expected `password_reset`.
- Playbook: Meko knowledge-base hit (semantic match) on the mimicry playbook's "Recognise it" section.
- Coordinator (gpt-oss): *"New device enrollment from unknown IP follows a prior login anomaly from the same
  device/IP. This matches the learned pattern pat-cd7c64f2… next expected step being a password reset. No recovery
  change has occurred yet, so a step-up…"* Step-up; the OTP went to the real owner; the attack ended.

## Two findings, both fixed after this run (not yet re-run live)

**1. The real model over-blocks lost-phone customers (6 wrong locks).** All six were legitimate: a contact change
from the customer's own established device and network, then a new phone. gpt-oss read "contact change, then new
device" as recovery abuse and blocked; the LLM verifier agreed. The offline stand-in never does this, which is
why it predicted 0. Fixes:
- A **ceiling** in code, mirroring the guardrail floor: a block needs hard evidence (a suspicious recovery change,
  a block guardrail, or risky money movement). Otherwise the decision is capped at step-up, which still stops an
  attacker (the OTP goes to the real owner) and verifies a real customer's new phone. Covered by a test with a
  stub model that always answers "block".
- Coordinator and verifier prompts now say explicitly that a recovery change with no unknown-device or
  unknown-network tag came from the customer's own device.

**2. The ring-hunter's exact-match searches do not work on semantic memory.** 55 `memory_search` calls asking
"which accounts touched device X" found 0 rings: search ranks by meaning, and device ids need exact matches.
The ring-hunter now indexes the run's memory change feed instead (0 searches) and still writes its `ring_link`
signals to Meko. Offline results are unchanged or slightly better, with fewer memory calls.
