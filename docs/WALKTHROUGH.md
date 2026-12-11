# Nemesis, explained

A plain-language tour of the whole project: what each piece does, how one event moves through it, where the
LLMs and Meko come in, and what every round of testing taught us (including what went wrong). Read this first;
the other docs go deeper on one topic each.

## 1. The setup in one paragraph

Nemesis runs a **simulated bank**: 150 synthetic customers with their own phones, networks, cities, login hours,
payees and usual amounts, generating about 2,000 events a week (logins, device changes, support tickets, payments).
Into that stream we plant **account takeovers**: attackers walking the kill chain 1 probe → 2 credential access →
3 foothold → 4 recovery abuse → 5 monetization test → 6 objective (moving the money). One account is the **vault**.
**Blue** (Nemesis) sees every event and answers allow, step-up (an OTP to the customer's registered phone) or
block. Blue never sees the labels saying which events are attacks; only the scorer does. Success means stopping
attacks **early in the chain**, never losing the vault, and not bothering real customers.

## 2. One event's journey

Take a login from a phone this customer has never used:

1. **Tier-0 rules** (plain code, free). The event is scored against *this customer's* baseline: unknown device
   +, unknown network +, unusual hour or city +. It also gets behaviour tags such as `unknown_device` and
   `unknown_ip`. About 88% of events score low and are allowed here with no LLM and no Meko call. Every one still
   gets a one-line explanation in `decisions.jsonl`.
2. **Channel agent** (LLM). An escalated login goes to the *login* agent. It does exactly **one Meko search**
   (anything recent on this account, device or network, from any agent) and gets up to the 15 latest related
   signals. It judges the event and writes **one signal** back to Meko: severity, kill-chain step, tags and
   rationale. This is the only way agents talk: the support agent's note about a suspicious ticket an hour ago
   is what the login agent finds now.
3. **Coordinator** (code + LLM). It adds up the account's evidence: decayed by time (24 h half-life), counted half
   if it comes from another account sharing the device. It estimates the kill-chain stage and checks **learned
   attack patterns** ("this sequence was followed by a password reset last time"). It applies **guardrails**
   that no model can loosen: vault access always needs a step-up, three channels flagged in a day needs a
   step-up, and money movement after an unconfirmed recovery change is blocked. Only if risk is high enough
   does it ask the LLM for allow, step-up or block, with the reason and the predicted next step.
4. **Ceiling** (code). A *block* needs hard evidence that a step-up would not work. Otherwise it becomes a
   step-up, because an OTP to the real owner stops an attacker just as well.
5. **Verifier** (LLM). When the decision is stricter than the guardrail floor, the verifier argues the innocent
   explanation and may soften it one level. It never softens below the floor, and never for large money
   movement, instruction-like ticket text, or recovery from an unknown device.
6. **Bank.** It applies the decision. A real customer passes an OTP; an attacker who does not control the phone
   fails it.
7. **Feedback** (code, one Meko write). A passed OTP writes a "verified" marker: older evidence on that account
   stops counting and the device becomes trusted. A failed OTP writes a "contained" marker on that device.
8. **Trace.** Every coordinator decision is written as a turn in a per-account Meko case conversation, with
   reasoning, plan and the ids of the memories it relied on.

In the background the **ring-hunter** (plain code) looks every 6 sim-hours at what was written to memory in the
last 72 hours. It links accounts that share a device or network. After the round, the **postmortem** (code)
turns confirmed attacks into patterns for next time (section 5).

## 3. What is an LLM and what is plain code

| Part | LLM? | Why |
|---|---|---|
| Tier-0 rules, baselines, tags | no | Cheap and deterministic. Decides what is worth an LLM call. |
| 4 channel agents (login, device, txn, support) | **yes** | Judge one event in context: the customer's normal plus other agents' signals. |
| Coordinator | **yes** (with code around it) | Risk, stage, guardrails and patterns are code; the final judgement and explanation are the LLM's. |
| Verifier | **yes** | The skeptic: is there an innocent story? |
| Guardrail floor, block ceiling | no | Hard limits a model cannot talk its way past. |
| Ring-hunter | no | Exact matching on devices and networks. Semantic search could not do it (section 6). |
| Postmortem, gate, regression replay | no | Learning must be auditable: every pattern says where it came from and what it matched. |
| Arena, referee, scorer | no | Has to be trusted by both sides. |

Offline, a **stand-in** (`--llm fake`) replaces every LLM with the rule scores. `--fake-damp 1.0` makes it as
lenient as the guardrails allow a real model to be. That gives free, reproducible "worst case" runs. Live runs
use gpt-oss-120b on Amazon Bedrock.

## 4. Where Meko is used

| Meko feature | What Nemesis uses it for | When |
|---|---|---|
| `memory_add` / `memory_search` in `rta-signals` | The shared blackboard: every agent's signals, verified and contained markers, ring links | Each escalated event: 1 search + 1 write |
| `conversation_create` / `conversation_add_message` | One case conversation per suspicious account; each decision is a turn with reasoning and plan (the traces) | Each coordinator decision |
| `track_token_usage` | LLM token cost on each trace | Each LLM decision |
| `memory_add` + `memory_promote` in `rta-patterns`; `memory_get_all(promoted)` | Learned attack patterns: vetted, promoted to the shared knowledge base, loaded at the start of a round | Between rounds |
| `knowledgebase_upload_document` / `knowledgebase_search` in `rta-playbooks` | One playbook per attack family; the coordinator cites the matching passage (hybrid search) when a pattern fires | Between rounds / on a pattern hit |
| `datapack_list`, `conversation_get`, `memory_get_by_id` | Setup checks, read-back checks | Rarely |

Every run has hard caps on LLM and Meko calls. Searches are never retried, and writes retry once, only on network
errors.

## 5. How we test it: four levels

| Level | What it is | Cost | What it can and cannot tell us |
|---|---|---|---|
| **Unit tests** (38, `pytest`) | Small checks of each rule and component, plus one regression test per bug found | free, about 4 s | That each mechanism does what it claims and that old bugs stay fixed. Not whether the whole system is good. |
| **Offline evaluation** (`nemesis eval`) | 5 configurations × 3 unseen seeds × 2 attack suites, rule stand-in at worst case and at rule level | free, minutes | Whether shared memory, the verifier and learned patterns actually help, and at what false-alarm cost. Not how a real LLM behaves. |
| **Live runs** (Meko + gpt-oss) | Full rounds against real Meko and a real model | about $0.07 and 600 Meko calls per round | Real model behaviour and real Meko behaviour. Only 3 such runs so far. |
| **Arena / co-evolution** (`nemesis arena`, `coevolve`) | An attacker that sees outcomes and adapts, round after round | free offline | Holes that scripted attacks never probe. The stronger the red team, the more this finds. |

What the unit tests cover, grouped:
- **Simulation:** same seed gives the same round; every attack has labels; normal traffic rarely escalates; the
  stealth suite stays under the rule thresholds.
- **Memory and budget:** signals survive Meko's text round-trip; private mode really hides other agents' signals;
  a call cap stops a run cleanly.
- **Blue:**
  - shared memory stops attacks earlier than private;
  - a lenient model cannot be trust-poisoned;
  - every event is explained, and traces cite evidence;
  - the verifier never softens large money movement;
  - the block ceiling holds against a model that always says "block";
  - the ring-hunter links accounts;
  - the rules-only baseline makes no LLM or memory calls;
  - the full system makes zero wrong locks and keeps the vault safe.
- **Learning:** the pattern matcher needs the right order; the gate rejects patterns that match real customers;
  learned patterns help on an unseen round; the regression replay rolls back harmful patterns.
- **Arena:**
  - the referee, not red, assigns the scored step;
  - a red agent that mislabels its actions cannot fake a breach;
  - a challenge allows a retry but a lock is final;
  - the black-box check catches imports of blue internals;
  - red memory persists between runs;
  - the LLM template parses, repairs and falls back;
  - co-evolution learns from arena fights.
- **Regression tests for arena findings:** quiet proxy logins do not earn trust; vault access never skips the
  guardrail; the adaptive red with team memory does not breach.

## 6. What each round of testing taught us

In order. Each line: what we ran → what we saw → what changed.

1. **Meko spike** (sandbox datapack) → memory search works across agents. `run_id` is only a label, so runs are
   kept apart by searching within each run's own conversation. Metadata must be JSON strings, and stored text
   comes back verbatim. → The memory layer was built around these facts ([meko-findings.md](meko-findings.md)).
2. **First live round, seed 7** (Meko + gpt-oss) → shared memory stopped 23 of 27 attacks vs 18 for private
   memory. Two "mimicry" attacks still succeeded. → The new offline stand-in reproduced the misses exactly: an
   attacker's device became "trusted" after two quiet logins, so the final transfer looked normal. Fix: trust
   needs several clean days, never comes from enrolment, and needs an OTP if the device was enrolled from an
   unknown network. Large transfers soon after a contact change are blocked ([results-seed7.md](results-seed7.md)).
3. **Wrong locks of real customers** → after an attack, a customer was blocked on their *own* phone by the
   attacker's leftover evidence, and lost-phone customers were blocked for changing their number. → A failed OTP
   now marks the attacker's device as "contained"; trust is tracked per device; blocks are proportionate.
4. **Stealth suite** (attackers who know the rules: proxy in the victim's city, usual hours, every event under
   the thresholds) → rules alone stop 30 of 44 at only 0.8 steps early. **Honest finding:** against the scripted
   attacks, plain rules are about as good as the agents. The case for Nemesis rests on attacks designed to slip
   past single-event rules.
5. **Learning loop** → patterns learned on seed 7 recognise attacks on seeds 11, 23 and 42 from their first two
   steps: 44 of 44 stopped at 3.34 steps early. The gate and the regression rollback each have a test that makes
   them fire.
6. **Live stealth round on Meko** (patterns loaded from Meko) → 0 takeovers, vault safe, 7 pattern hits citing
   Meko playbooks. But **6 wrong locks**: the real model reads "contact change, then a new phone" as an attack
   even from the customer's own device; the offline stand-in never does this. → The block ceiling and clearer
   prompts. Also, the **ring-hunter found 0 rings** in 55 searches, because Meko search ranks by meaning and
   cannot do exact device-id lookups. → It now reads the memory change feed directly
   ([results-live-stealth.md](results-live-stealth.md)).
7. **Arena, today** → two arena bugs first: red could fake a breach by mislabelling steps, and a challenged
   attacker could never retry. With those fixed, a simple adaptive red that remembers what got its team caught
   **breached 6 of 6 accounts including the vault** against a blue without learned patterns. Causes: the vault
   guardrail only ran on escalated events, and three quiet proxy logins earned device trust. Three over-blocking
   bugs turned up while fixing these. → All five are fixed with regression tests. Blue that learns from one fight
   now holds the same red at step 2 ([results-arena.md](results-arena.md)).

The pattern across all of these: **every new kind of test found something the previous kind could not.** The
offline stand-in cannot over-block the way a real model does, and scripted attackers never probe the gaps an
adaptive one finds. That is why the red team matters.

## 7. What is missing or weak

**Not validated live.** Every fix after the live stealth round has only been tested offline: the block ceiling,
the feed-based ring-hunter and today's five fixes. One live round (about $0.07, about 600 Meko calls) would
confirm them.

**Evaluation gaps**
- 3 evaluation seeds instead of the 5 in the plan. Only 3 full live rounds in total.
- Baseline (b), "one big LLM reading the whole log", was never built. Shared vs private memory and rules-only are
  the comparisons we have.
- Self-consistency voting (decide three times, take the majority) was planned as opt-in and not built.

**Costs we pay**
- More friction than plain rules: in the worst case the full system has 22 false step-ups vs 24 for rules only,
  but at rule level it has 34–40 vs 24–25.
- Stricter device trust (today's fix) raised worst-case false step-ups from about 16 to 22.
- Real customers never get locked out in the offline evaluation, but every step-up is still an OTP they have to
  answer.

**Simplifications in the simulation**
- Legit customers always pass OTPs, even lost-phone ones.
- Attackers cannot SIM-swap.
- There is no merchant or card fraud.
- 150 customers, one week per round.

**Red side**
- Only no-LLM baselines exist (`scripted`, `adaptive`); the LLM red team is yours.
- The `rta-red` Meko datapack (for red's own memory) has not been created. Red memory is a local JSON file for
  now.
- The black-box check is a static scan of imports. Running red in a separate process would be stricter.

**Presentation**
- The dashboard is a static HTML page per run, not an interactive "inject an attack" demo.
- There is no demo video or final report yet.

## 8. Where to start on the red team

[RED_TEAM_INTERFACE.md](RED_TEAM_INTERFACE.md): subclass `LLMRedTemplate`, write `complete(prompt)` for your model,
run `nemesis arena --red yourmodule:YourRed --brief`, then `nemesis coevolve` to see whether blue can keep up. The
numbers to beat are in that file. The most useful thing your red team can do is find the next hole like the ones in
section 6, step 7.
