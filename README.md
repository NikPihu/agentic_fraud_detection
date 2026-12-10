# Nemesis

Multi-agent account-takeover detection with shared memory. Four channel agents (login, device,
transactions, support) and a coordinator watch a simulated bank. They pass evidence to each other only
through [Meko](https://www.yugabyte.com/meko/) memory, so they can link weak signals from different
channels into one attack and stop it before the takeover completes. Every allow, step-up or block comes
with a trace that cites the memories it relied on.

Built for ContextCon Challenge 03, "Remember the Attacker" (agentic fraud detection). A separate adaptive
red team will attack the same bank and try to reach a protected vault account; if it gets there, Nemesis failed.

## Results so far (seed 7, full round, real Meko + gpt-oss-120b on Bedrock)

| | Shared Meko memory | Private memory only |
|---|---|---|
| Attacks stopped before takeover | **23 / 27** | 18 / 27 |
| Takeovers | **2** | 6 |
| Mean steps early (of a 6-step kill chain) | **3.35** | 2.83 |
| Vault breached | no | no |
| Legit false step-ups / wrong locks | 22 / 2 | 6 / 1 |
| LLM cost for the round | $0.07 | $0.05 |

Shared memory matters most for attacks whose steps look harmless on any one channel (trust poisoning,
mimicry, channel hopping). Full breakdown, three trace walkthroughs and the misses:
[docs/results-seed7.md](docs/results-seed7.md).

## How context is managed

The hard part of multi-agent detection is not the model; it is deciding what each agent gets to see.
Nemesis treats context as a scarce, untrusted and time-ordered resource.

**What reaches a model at all**
- A cheap rule layer (tier 0) scores every event against that user's own learned baseline (devices,
  IPs, cities, hours, payees, amounts). Only about 11% of events are escalated to an LLM agent and to Meko;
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

**Untrusted context**
- Customer-written text (support tickets) is wrapped as untrusted data, stripped and truncated, and never
  treated as instructions. Instruction-like text is itself a high-risk signal.
- Hard guardrails sit outside the model: a channel agent can raise risk but cannot erase the rule
  evidence, and the coordinator cannot go below a floor (vault access needs step-up; three channels flagged
  within a day needs step-up; money movement after a suspicious recovery is blocked).

**Traces and accounting**
- Every coordinator decision is a turn in a per-account Meko case conversation with `reasoning` and a
  `plan` (stage reached, predicted next step, action), linked to evidence memory ids, with LLM token usage
  recorded on the same trace.
- Every run has hard caps on LLM and Meko calls and stops cleanly when one is hit. Searches are never
  retried (a failed search counts as "no evidence"); writes retry once on network errors only; malformed
  model output gets one repair attempt, then falls back to the rules.

## Architecture

```
event stream ──► tier-0 rules + per-user baselines ──(escalated ~11%)──► channel agent (login|device|txn|support)
                                                                             │  search + write signals
                                                                             ▼
                                                                    Meko shared memory (rta-signals)
                                                                             │  evidence
                                                                             ▼
                                   bank ◄── allow / step-up / block ◄── coordinator (risk, stage, guardrails)
                                                                             │
                                                                             ▼
                                                           Meko case conversation (reasoning, plan, tokens)
```

Kill chain used by every component: 1 probe, 2 credential access, 3 foothold, 4 recovery abuse,
5 monetization test, 6 objective. "Steps early" = 6 minus the step at which an attack was stopped.

## Layout

```
src/nemesis/sim/      simulated bank, users, normal traffic, 7 scripted attack families (sealed labels)
src/nemesis/memory/   memory backends: local (shared / private-only) and Meko over MCP
src/nemesis/blue/     tier-0 rules, LLM clients, channel agents, coordinator, pipeline, prompts
src/nemesis/eval/     metrics: caught before takeover, steps early, false positives, vault breach
scripts/              Meko validation spike, shared-vs-private comparison
docs/                 plan, Meko findings
tests/                pytest suite (offline)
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
.venv\Scripts\python -m nemesis generate --seed 7
.venv\Scripts\python -m nemesis run --seed 7 --memory local --llm fake            # offline, shared memory
.venv\Scripts\python -m nemesis run --seed 7 --memory local-private --llm fake    # offline, no shared memory
.venv\Scripts\python -m nemesis run --seed 7 --limit 200 --dry-run              # estimate LLM/Meko calls first
.venv\Scripts\python -m nemesis meko-check                                       # read-only connection check
.venv\Scripts\python -m nemesis run --seed 7 --memory meko --llm converse --limit 200 --max-llm-calls 30 --max-meko-calls 60
.venv\Scripts\python -m pytest
```

Run outputs (`summary.json`, `traces.jsonl`) go to `data/runs/<run_id>/`.

## Status

Base version works end to end on real Meko and Bedrock. Next: verifier agent (argues the innocent
explanation to cut false positives), ring-hunter (cross-account clusters), postmortem learning between
rounds, then the adaptive red team and a live demo dashboard. Plan: [docs/PLAN.md](docs/PLAN.md).
