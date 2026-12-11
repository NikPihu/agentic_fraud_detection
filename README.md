# Nemesis

Multi-agent account-takeover detection with shared memory. Four channel agents (login, device,
transactions, support) and a coordinator watch a simulated bank. They pass evidence to each other only
through [Meko](https://www.yugabyte.com/meko/) memory, so they can link weak signals from different
channels into one attack and stop it before the takeover completes. Every allow, step-up or block comes
with a trace that cites the memories it relied on.

Built for ContextCon Challenge 03, "Remember the Attacker" (agentic fraud detection). A separate adaptive
red team will attack the same bank and try to reach a protected vault account; if it gets there, Nemesis failed.

New here? [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md) explains the whole system in plain language: one event's
journey, which parts are LLMs and which are plain code, and what every round of testing taught us.

## Results

Offline evaluation on seeds 11, 23 and 42, which the learned patterns never saw (they were learned from seed 7).
Rules stand in for the LLM at the **worst case the guardrails allow** (every agent as lenient as permitted).
Two attack suites: the 7 scripted families, and a **stealth suite** of rule-aware attackers (proxy in the
victim's city, usual hours, steps spread over days, every single event under the rule thresholds).

| Stealth suite | Stopped before takeover | Steps early (of 6) | False step-ups | Wrong locks |
|---|---|---|---|---|
| (a) rules only, no memory | 30 / 44 | 0.80 | 24 | 0 |
| (c) agents, private memory | 30 / 44 | 0.80 | 19 | 0 |
| (d) agents, shared memory | 38 / 44 | 2.16 | 22 | 0 |
| (d) + verifier + ring-hunter | 38 / 44 | 2.29 | 22 | 0 |
| **(e) + learned attack patterns** | **44 / 44** | **3.34** | 22 | 0 |

No configuration lost an account or the vault (attacks not counted as stopped are ring decoys that never cash out).
The difference is **how early** an attack is stopped: shared memory links weak signals across channels, and
learned patterns recognise a known attack from its first two steps. On the scripted suite the full system stops
76/76 at 3.45 steps early. Full tables, the rule-level setting and per-family results:
[docs/eval-offline-worstcase.md](docs/eval-offline-worstcase.md), [docs/eval-offline-rulelevel.md](docs/eval-offline-rulelevel.md).

**Live run of the full system** (seed 11 stealth suite, Meko + gpt-oss-120b, patterns loaded from Meko): 0 takeovers,
vault safe, 12/15 stopped (the rest are ring decoys), 2.83 steps early, 7 learned-pattern hits each citing a Meko
playbook passage, 287 LLM calls for $0.07, 619 Meko calls with 0 failures. It also exposed 6 wrong locks of
lost-phone customers by the real model and a ring-hunter that semantic search could not serve; both are fixed in
code and tests but not yet re-run live: [docs/results-live-stealth.md](docs/results-live-stealth.md).

**Arena: red learns, blue learns.** An adaptive attacker that remembers which actions got its team caught breached
6 of 6 accounts, vault included, against a blue that did not learn. It exposed two holes: vault access skipped
the guardrail when the rules did not escalate it, and quiet proxy logins earned device trust. Both are fixed, along
with three over-blocking bugs found the same way. Now the same attacker reaches 0 breaches, and once blue learns
from one fight (6 patterns promoted), red never gets past credential access again: mean depth 3.67 falls to 2.17.
[docs/results-arena.md](docs/results-arena.md).

First live run (seed 7, base version): shared memory stopped 23/27 vs 18/27
for private memory, for $0.07 of LLM calls. Diagnosis of its 2 misses and the fix, plus three trace walkthroughs:
[docs/results-seed7.md](docs/results-seed7.md).

## How context is managed

The hard part of multi-agent detection is not the model; it is deciding what each agent gets to see.
Nemesis treats context as a scarce, untrusted and time-ordered resource.

**What reaches a model at all**
- A cheap rule layer (tier 0) scores every event against that user's own learned baseline (devices,
  IPs, cities, hours, payees, amounts). Only about 12% of events are escalated to an LLM agent and to Meko;
  the rest never cost a token or a memory call.
- The coordinator only runs when an account's accumulated risk crosses a threshold, a high-severity signal
  lands, or a sensitive action happens (password reset, contact change, new payee, transfer, vault access).

**Shared memory as the only channel between agents**
- Agents never call each other. Each escalated event costs exactly one Meko search (account OR device OR
  IP, a single query) and one write. A login agent's signal is what the device agent sees an hour later.
- Signals are stored as one explicit structured line (sim time, sequence, agent, account, device, IP,
  channel, severity, kill-chain step, rationale) plus JSON metadata, so memory extraction cannot blur
  the fields detection depends on. The spike confirmed Meko keeps the line verbatim.
- Meko ranks by relevance, not time, so ordering is ours: results are re-sorted by sim time and sequence.
- Each run writes under its own Meko conversation and searches are scoped to it, so old runs never leak
  into a new one. Cross-run recall (learning from past attacks) is a deliberate, separate query.

**Keeping each prompt small and relevant**
- An agent's prompt holds the current event, a one-line summary of the user's baseline, and at most the
  15 most recent related signals from a 72-hour window. Nothing else.
- Evidence decays with a 24-hour half-life; signals from other accounts sharing a device or IP (ring
  evidence) count half; signals tied to a different device count half when the current device is established.
- A passed OTP step-up is written back to memory as a verification marker, and older evidence on that
  account stops counting, except suspicious recovery signals, because an attacker who hijacked the phone
  number passes OTPs too.
- Identical searches within a run are served from a cache that any related write invalidates.
- After an attacker fails an OTP on a device, that device is marked contained in memory, so its evidence stops
  convicting the real owner on their own established device.
- Baselines only absorb what has earned trust: a new device is never trusted from its own enrolment, needs
  clean use on two different days including at least once from a network the customer already uses, and one
  enrolled from an unknown network needs a passed OTP first.
  Otherwise an attacker could poison the very context the agents compare against.

**Untrusted context**
- Customer-written text (support tickets) is wrapped as untrusted data, stripped and truncated, and never
  treated as instructions. Instruction-like text is itself a high-risk signal.
- Hard guardrails sit outside the model: a channel agent can raise risk but cannot erase the rule
  evidence, and the coordinator cannot go below a floor (vault access always reaches the coordinator and needs
  step-up; three channels flagged within a day needs step-up; money movement after an unconfirmed recovery change
  is blocked). There is also a ceiling: a block needs hard evidence that a step-up would not work, because an
  OTP to the real owner stops an attacker just as well and costs a real customer far less.

**Memory across rounds ("remember the attacker")**
- After a round, a postmortem turns confirmed attacks into patterns: the first 2-3 escalated steps (event
  type + behaviour tags, which come from the rule layer, not from LLM wording) and the step that came next.
- A gate rejects any pattern that would also have fired on more than one legit customer. A regression replay
  re-runs earlier rounds with the new patterns and rolls them back if they cost a catch or add false alarms.
- Vetted patterns go to Meko (`rta-patterns`: `memory_add`, then `memory_promote` into the shared knowledge base),
  with one playbook per attack family in `rta-playbooks`. The next round loads them at start; when an account's
  memory matches a prefix, the coordinator steps up before the predicted next step and cites the playbook passage
  (hybrid `knowledgebase_search`).

**Traces and accounting**
- Every event gets a one-line explanation in `decisions.jsonl` (allows included: which layer allowed it and why).
- Every coordinator decision is a turn in a per-account Meko case conversation with `reasoning` and a
  `plan` (stage reached, predicted next step, action), linked to evidence memory ids, with LLM token usage
  recorded on the same trace.
- Every run has hard caps on LLM and Meko calls and stops cleanly when one is hit. Searches are never
  retried (a failed search counts as "no evidence"); writes retry once on network errors only; malformed
  model output gets one repair attempt, then falls back to the rules.

## Architecture

```
event stream ─► tier-0 rules + per-user baselines ─(escalated ~12%)─► channel agent (login | device | txn | support)
                                                                          │ 1 search + 1 write
                                                                          ▼
     ring-hunter (every 6h: links accounts      ◄────────────►   Meko shared memory (rta-signals)
     sharing a device/IP, writes ring links)                              │ evidence
                                                                          ▼
     learned patterns + playbooks  ───────────────────────►  coordinator: risk, stage, next step, guardrails
     (rta-patterns, rta-playbooks)                                        │ proposed step-up / block
                                                                          ▼
                                                             verifier: argues the innocent explanation
                                                                          │ final decision
                                                                          ▼
                                    bank (allow / step-up / block) ◄──────┴──► Meko case conversation (trace)

after the round:  postmortem ─► gate ─► promote ─► regression replay (rollback if worse)
```

| Agent | Role |
|---|---|
| login-, device-, txn-, support-agent | Judge escalated events on their channel against the user's baseline and other agents' signals in memory |
| coordinator | Per-account case: risk with decay, kill-chain stage, predicted next step, guardrails, learned-pattern match |
| verifier | The skeptic: may soften a decision one level if an innocent story explains every risky fact; never for large money movement or recovery from an unknown device |
| ring-hunter | Periodic cross-account sweep over the memory change feed; links accounts sharing a device or network |
| postmortem | Between rounds: extracts, gates, promotes and regression-tests attack patterns |

Kill chain used by every component: 1 probe, 2 credential access, 3 foothold, 4 recovery abuse,
5 monetization test, 6 objective. "Steps early" = 6 minus the step at which an attack was stopped.

## Layout

```
src/nemesis/sim/      simulated bank, users, normal traffic, 7 scripted families + stealth suite (sealed labels)
src/nemesis/memory/   memory backends: local (shared / private-only) and Meko over MCP
src/nemesis/blue/     tier-0 rules, LLM clients, channel agents, coordinator, verifier, ring-hunter, patterns, prompts
src/nemesis/learn/    postmortem, gate, pattern store, regression replay, Meko sync (patterns + playbooks)
src/nemesis/arena/    frozen red-team interface, referee, online arena, co-evolution loop, example red agents,
                      LLM red-agent template
src/nemesis/eval/     metrics, multi-seed evaluation harness, HTML case-file dashboard
docs/                 plan, Meko findings, results, offline evaluations, red-team interface
tests/                pytest suite (offline, 38 tests)
```

## Setup

```
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
copy .env.example .env      # fill in keys locally; never commit them
```

`.env` holds the Meko API key and either a Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`) or AWS credentials.
LLM providers: `fake` (offline rules), `converse` (any Bedrock model, default gpt-oss-120b),
`bedrock` (Claude on Bedrock), `anthropic`.

## Run

```
.venv\Scripts\python -m nemesis run --seed 7 --suite stealth                     # offline round + dashboard (data/runs/<id>/report.html)
.venv\Scripts\python -m nemesis run --seed 7 --memory local-private             # baseline: no shared memory
.venv\Scripts\python -m nemesis run --seed 7 --policy rules-only                # baseline: single-event rules
.venv\Scripts\python -m nemesis learn --runs <run_id> [<run_id> ...]             # postmortem -> gate -> promote -> replay
.venv\Scripts\python -m nemesis run --seed 11 --suite stealth --patterns local  # use learned patterns
.venv\Scripts\python -m nemesis eval --seeds 11 23 42 --damp 1.0 --with-patterns # every baseline/ablation, both suites
.venv\Scripts\python -m nemesis arena --red adaptive --brief                    # online fight vs an adaptive red agent
.venv\Scripts\python -m nemesis coevolve --tag exp1 --red adaptive --rounds 4     # red and blue both learn, round after round
.venv\Scripts\python -m nemesis run --seed 7 --limit 200 --dry-run              # estimate LLM/Meko calls before paying
.venv\Scripts\python -m nemesis meko-check                                       # read-only connection check
.venv\Scripts\python -m nemesis run --seed 7 --memory meko --llm converse --patterns meko --limit 200 --max-llm-calls 40 --max-meko-calls 80
.venv\Scripts\python -m pytest
```

`--llm` defaults to `fake` (offline, free); paid providers must be named explicitly. `--fake-damp 1.0` makes the
offline stand-in as lenient as the guardrails allow a real model to be. Each run writes `summary.json`,
`decisions.jsonl` (every event explained), `signals.jsonl`, `traces.jsonl`, `attacks.json` and `report.html`.

## Red team

The adaptive red team plugs into a frozen interface: implement `start()` and `act()` (or subclass the LLM template
and write only the model call), and the arena runs it against live blue decisions, showing it only
attacker-visible outcomes. The arena, not red, assigns the scored kill-chain step and confirms breaches.
Guide: [docs/RED_TEAM_INTERFACE.md](docs/RED_TEAM_INTERFACE.md).

## Status

Done: bank sim with scripted and stealth suites; 8 agents (4 channel agents, coordinator, verifier, ring-hunter,
postmortem); learning loop with gate and regression rollback; online arena with referee, retries, red team
memory and black-box check; co-evolution loop; LLM red-agent template; evaluation harness; HTML dashboard; learned
patterns and playbooks live in Meko (`rta-patterns`, `rta-playbooks`); full system run live on Meko + Bedrock.
Next: the adaptive LLM red team, a live re-run of blue after the fixes, demo video. Known gaps:
[docs/WALKTHROUGH.md](docs/WALKTHROUGH.md#7-what-is-missing-or-weak).
Plan: [docs/PLAN.md](docs/PLAN.md).
