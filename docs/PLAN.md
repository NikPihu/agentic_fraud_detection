# ContextCon: "Remember the Attacker" base plan v1

## 1. Context
- **Hackathon:** ContextCon Challenge 03 (agentic fraud detection, Yugabyte). Due **Jan 17, 2027**.
- **Judging:** Meko use 30%, impact 25%, execution 20%, innovation 15%, presentation 10%.
- **Brief requires:**
  - About 2,000 synthetic events with planted takeovers
  - Multiple detection agents sharing memory through Meko
  - Results: caught before takeover, false positives, steps early
  - At least 3 trace walkthroughs
  - With- vs. without-shared-memory comparison
- **Our angle: a two-sided fight in a closed simulation.**
  - **Blue:** detection agents that share and learn through Meko.
  - **Red:** an adaptive attacker trying to reach a protected **vault** record in a simulated bank.
  - If red reaches the vault, blue failed. Both sides improve round over round.
- **Split:**
  - Claude builds the sim, blue, arena, eval, learning loop, dashboard and a scripted baseline attacker.
  - The user builds the adaptive red team on open-source models against a frozen interface.
- **Scope:** synthetic data only, our own system, no real targets.

**This session builds the base version:**
- The bank sim and the scripted attacker
- The blue core (tier-0 rules, 4 channel agents, coordinator)
- The Meko connection, verified end-to-end

---

## 2. System design (consolidated)

### 2.1 `sim/`: the simulated bank
- **Users:** about 150 synthetic users, each with a home city, usual devices, login hours, payees, amounts and support history.
- **4 channels:**
  - login (attempt/success/fail/MFA)
  - device (new/fingerprint change/emulator)
  - transaction (payment/new payee/transfer)
  - support (reset/email or phone change/ticket text)
- **Vault:** one high-value account. Reaching it means completing the takeover chain.
- **Round:** about 2,000 events built from normal traffic plus planted attacks, seeded and reproducible.
- **Labels:** attack id and kill-chain step per event, **sealed**. Only `eval/` reads them.
- **Bank state** applies blue's decisions (lock, step-up challenge) and reports attacker-visible outcomes.

### 2.2 Kill chain (shared vocabulary for blue, red and eval)
1. Probe
2. Credential access
3. Foothold (new device/location)
4. Recovery abuse (reset/contact change)
5. Monetization test (small txn/new payee)
6. Objective (large transfer/vault)

"Steps early" is measured against this chain: final step minus the step where blue stopped the attack.

### 2.3 Scripted attack families (baseline red; the user's adaptive red comes later)
- **Brute speed:** the full chain, fast.
- **Low-and-slow:** the same chain spread out over time.
- **Channel hopping:** each step through a different channel. *This is the key Meko proof.*
- **Mimicry/warm-up:** looks like the real user before striking.
- **Distributed ring:** spread across many accounts that share devices and IPs.
- **Trust poisoning:** behaves cleanly first, then exploits the trust it built.
- **Support-text injection:** ticket text that tries to steer the LLM.

Each family has mutated variants, and some variants are held out for testing only.

### 2.4 Blue: 8 agents in total, built in stages
| Agent | Stage | Role |
|---|---|---|
| `login-agent`, `device-agent`, `txn-agent`, `support-agent` | **Base (now)** | Judge escalated events for their channel. Read other agents' signals on the same account/device/IP from Meko. Write their own risk signals. |
| `coordinator` | **Base (now)** | Per-account case. Accumulates evidence, estimates kill-chain stage and predicts the next step, then decides **allow / step-up / block** and writes a trace. |
| `verifier` | Later | The skeptic. Argues the innocent explanation before any block, to cut false positives. |
| `ring-hunter` | Later | Periodic cross-account search for shared devices, IPs, payees and timing clusters. |
| `postmortem` | Later | Learns between rounds. Turns misses and false positives into patterns and promotes them through a gate. |

**Plain code, not agents:** tier-0 rules, router, guardrails, trace formatting, arena, scorer.

**Mechanisms that give blue its depth:**
1. **Tier-0 pre-filter.** Only suspicious events reach LLMs and Meko, which protects cost and quota.
2. **Per-user behavioural baselines.** Agents judge deviation from *this user's* normal.
3. **Evidence accumulation with decay** per account. Weak signals add up.
4. **Kill-chain stage estimate and next-step prediction.** Step-up is placed *before* the next step, which is how attacks get caught early.
5. **Hard guardrails the LLM can't loosen.** For example, vault access always needs step-up, and 3 or more channels flagged within 1 hour means at least a step-up.
6. **Structured, validated outputs.** Malformed output is retried, then falls back to rules.
7. **Self-consistency on borderline cases.** Decide 3 times and take the majority. Disagreement means step-up.
8. **Untrusted text hygiene.** Support text is treated as data, never as instructions.
9. **Memory hygiene:**
   - provenance on every signal
   - one channel can't *lower* risk
   - trust decays over time
   - promotion is gated
10. **Fail-safe.** If Meko or the LLM is down, fall back to rules and log it.

### 2.5 Meko usage
- **Datapacks (long-lived, never recreated, because every datapack ever created counts toward the limit):**
  - `rta-signals`
  - `rta-patterns`
  - `rta-playbooks` (knowledge base)
  - `rta-red`
  - `rta-sandbox`
- **Memory fields:** `agent_id` per agent, and `run_id` = round. Metadata holds account, device, IP, channel, severity, sim time, sequence number and source event id.
- **Fast path (live, within a round):** channel agents `memory_add` signals and `memory_search` each other's signals.
  - Fallback if cross-agent recall is restricted: one **case conversation** per suspicious account. Agents post with `conversation_add_message`, and the coordinator reads with `conversation_get` / `context_search`.
- **Slow path (between rounds):** `memory_promote` sends confirmed patterns to collective memory. Playbooks are updated with `knowledgebase_upload_document`.
- **Traces:** every decision is a conversation turn with `reasoning` and `plan`, linked to evidence memory ids.
- **Other features:**
  - `track_token_usage` on every LLM call
  - `artifact_put` for round reports
  - self-learning tools if enabled
- **Ordering is ours, not Meko's.**
  - Search ranks by relevance, writes land after a few seconds, and mem0 extraction may rewrite text.
  - So every signal carries sim time and a sequence number in both text and metadata.
  - The coordinator sorts results itself.
  - Read-after-write is checked with `memory_get_by_id` before a decision.
- **Quota:** free tier is one-time (1,000 searches each for memory, knowledge base and context). The Standard upgrade is requested. Every run logs a Meko call counter.

### 2.6 Arena, eval and learning (later phases)
- **Arena rules of engagement:**
  - Red acts only through bank actions and sees only attacker-visible feedback.
  - Red has an action budget.
  - Only the arena confirms breaches.
- **Eval:**
  - Metrics: caught before takeover, steps early, false positives, vault breaches, tokens and Meko calls per decision.
  - Baselines:
    - (a) rules only
    - (b) one LLM with the full log
    - (c) private memory only
    - (d) Meko shared memory
    - (e) (d) plus learning
  - At least 5 seeds, held-out families, per-component ablations, failure injection.
- **Learning loop:**
  1. Postmortem
  2. Gate (ground truth plus 2-channel corroboration, optional human approval in the portal)
  3. Promote
  4. Regression replay of the attack archive, with rollback if old catches are lost or false positives rise

### 2.7 Red team theory (the user's part; summary)
- **Threat model:**
  - Goal: reach the vault.
  - Acts only through bank actions, within a budget.
  - Sees only attacker-visible outcomes.
- **Representation:** an attack is a structured sequence of typed steps (channel, timing, device/IP, amount, account, text). That makes it mutable, comparable and replayable.
- **Learning approaches:**
  1. Scripted (ours)
  2. Evolutionary mutation (fuzzing-style)
  3. LLM planner with reflective memory in the `rta-red` datapack (Reflexion-style)
  4. Bandit over attack families

  **Recommended:** 3 + 2, with 4 for budget allocation.
- **Fitness:** depth reached, with breach scoring highest. Penalise actions used and early lockouts. Add a **novelty bonus** with a MAP-Elites-style archive, so red doesn't collapse onto one trick.
- **Co-evolution pitfalls and fixes:**
  - Cycling: replay the archive.
  - Overfitting: held-out families.
  - Collapse: novelty bonus.
  - Reward hacking: only arena-confirmed breaches count.
  - Unfair fights: equal budgets.
- **Testing modes:**
  - **Black-box red** (main metrics)
  - **Grey-box red** (knows the channels and kill chain)
  - **White-box red** (knows blue's rules and prompts; Kerckhoffs stress test, upper bound)
  - **White-box review of blue's own code** (finds logic holes, which become regression tests)

  Classic app pentesting (Trident-style code and infrastructure bugs) is out of scope: the challenge judges behavioural fraud detection, not software vulnerabilities.
- **Red metrics:** breach rate, mean depth, diversity (archive cells filled), **time-to-patch**, transfer across blue variants.
- **Reading list:**
  - Perez 2022, Red Teaming LMs with LMs: https://arxiv.org/abs/2202.03286
  - Shinn 2023, Reflexion: https://arxiv.org/abs/2303.11366
  - Mouret & Clune 2015, MAP-Elites: https://arxiv.org/abs/1504.04909
  - Samvelyan 2024, Rainbow Teaming: https://arxiv.org/abs/2402.16822
  - Greshake 2023, Indirect Prompt Injection: https://arxiv.org/abs/2302.12173
  - Chen 2024, AgentPoison: https://arxiv.org/abs/2407.12784
  - Dong 2025, MINJA: https://arxiv.org/abs/2503.03704
  - Cemri 2025, Why Do Multi-Agent LLM Systems Fail?: https://arxiv.org/abs/2503.13657

### 2.8 Phases and calendar
| Phase | What | When |
|---|---|---|
| 0 | Meko validation spike (go/no-go) | Now |
| 1 | Bank sim plus scripted attacker | Now |
| 2 | Blue core: rules, 4 channel agents, coordinator, Meko, traces | Now (base); polish week 2 |
| 3 | Arena, eval, baselines; verifier and ring-hunter | Week 3 (Dec 24–30) |
| 4 | Learning loop, regression, poisoning defense | Week 4 (Dec 31–Jan 6) |
| 5 | Red interface frozen, handed to the user, co-evolution runs | Week 4–5 |
| 6 | Dashboard (inject attack), 3 traces, README, report, video | Week 5 (Jan 7–17) |

---

## 2.9 LLM choice: Amazon Bedrock for blue (decided), OpenRouter free only for red tinkering

**Why not OpenRouter free (50 requests/day):**
- One 2,000-event round needs roughly **300–600 LLM calls**:
  - Tier 0 escalates about 10–20% of events.
  - Each escalated event gets 1 channel-agent call.
  - Each triggered case adds coordinator calls.
- Multiply by 5 seeds and 5 baselines, and the free limit covers about **10% of a single round per day**.
- Free models also rotate, get rate-limited and handle tool calls unevenly. That makes results unreproducible, which defeats the "foolproof results" goal.
- **Still useful for:** your red-team prompt experiments on open-source models.

**Why Bedrock with Claude Haiku 5.5:**
- **Cheapest capable model.** Anthropic list price for Claude Haiku 5.5 is **$0.10 per million input tokens and $0.50 per million output tokens**.
  - Bedrock sets its own partner pricing, so check the Bedrock pricing page.
  - Claude Sonnet 5.5 is $2 / $10.
- **Rough cost per round:**
  - Channel agents on Haiku 5.5: about 500 calls × (1.5K in + 0.3K out) ≈ **$0.15**.
  - Coordinator on Haiku 5.5: about **$0.05**. On Sonnet 5.5: about **$1.40**.
  - That's roughly **$0.20 per round all-Haiku**, or **$1.60 with a Sonnet coordinator**.
- **What $100 buys:** around 60 rounds with a Sonnet coordinator, or hundreds all-Haiku. That's plenty, and development runs use `FakeLLM` for free anyway.
- **Effort settings:**
  - Haiku 5.5 thinks by default (effort defaults to `medium`, and thinking is billed as output).
  - Set `effort: "low"` for channel agents and `"medium"` for the coordinator, then measure.
- **Plan:**
  - Start **all-Haiku**.
  - Upgrade only the coordinator to Sonnet 5.5 if traces show weak reasoning.
  - The comparison (Haiku vs. Sonnet coordinator) is itself a useful result.

**⚠ Check before relying on the $100:**
- **Credits:** confirm in AWS Billing → Credits that your sign-up credits apply to Bedrock *Anthropic* models. Third-party model charges aren't always covered.
  - If they aren't covered, fallbacks are Amazon Nova Micro/Lite (first-party, covered, weaker reasoning) or Anthropic's API directly.
- **Budget alarm:** set one in AWS Budgets at $10, $25 and $50.

**Code details (read from the claude-api skill):**
- Client: Python `AnthropicBedrockMantle(aws_region="...")`.
- Model ids: `anthropic.claude-haiku-5-5` and `anthropic.claude-sonnet-5-5`.
- The `llm.py` interface stays provider-agnostic, so `FakeLLM` / Bedrock / Anthropic direct are a config switch.

## 3. How to connect Meko and Bedrock (user steps)
Meko's docs say **command-line OAuth is currently rejected for Claude Code, so use an API key.**

1. In the Meko portal: **Settings → API Keys → Generate API key**. Copy it right away, because it's shown only once and starts with `mko_tkn_`.
2. Open PowerShell in the project folder and run this, replacing the placeholder with your key:
   ```
   claude mcp add --scope local --transport http meko https://mcp.mekodata.ai/mcp --header "Authorization: Bearer <your-key>" --header "User-Agent: meko-mcp-installer/1.0"
   ```
   - `--scope local` keeps the key in your private Claude config for this folder only. It is **not** written to a project file that could be committed.
   - Keep the `Bearer` prefix and the `User-Agent` header. Meko rejects requests without them.
3. Create `.env` in the project folder (I'll add `.env.example` and `.gitignore` first), containing:
   - `MEKO_API_KEY=mko_tkn_...`
   - `AWS_REGION=us-east-1` (or whichever region offers Claude Haiku 5.5 to you)
   - `RTA_LLM_PROVIDER=bedrock`
4. **Bedrock setup (AWS console):**
   - Bedrock → **Model access**: enable Claude Haiku 5.5 and Claude Sonnet 5.5. Anthropic models may ask for a short use-case form.
   - IAM: create a user (or SSO profile) with Bedrock invoke permissions, then run `aws configure` locally. The credentials live in `~/.aws`, not in `.env` and not in chat.
   - Billing: check the credits and set budget alarms (section 2.9).
5. **Never paste keys in chat.**
6. Restart this Claude session so the `meko` tools load.
7. Check it worked: ask me to "list my datapacks in Meko".
8. **Don't install the meko-skills auto-capture hooks** for this project. They'd log our dev chat into Meko and use up quota.

---

## 3.1 Key-paste checkpoints (Claude stops and asks at each)
- **Status:**
  - The user has added the Meko MCP connector and has a Meko API key and an AWS Bedrock API key.
  - **No key is ever pasted in chat.**
- **Checkpoint 1, after Step A scaffold:**
  - Claude creates `.env.example` and a `.gitignore` that excludes `.env`, then **stops**.
  - The user copies `.env.example` to `.env` and fills in:
    - `MEKO_API_KEY=mko_tkn_...`
    - `AWS_BEARER_TOKEN_BEDROCK=...` (the env var AWS uses for Bedrock API keys)
    - `AWS_REGION=...`
  - The user replies "done". Claude only checks that the variables are *present*, never prints their values.
  - If the Anthropic Bedrock client doesn't accept the Bedrock API key, the fallback is `aws configure` with IAM credentials stored in `~/.aws`.
- **Checkpoint 2, before the first Meko call from Claude's own MCP tools:**
  - The meko tools aren't loaded in this session yet, so the user restarts the session after approving this plan.
  - Claude then lists datapacks (read-only).
  - Claude asks before creating the 5 `rta-*` datapacks.
- **Checkpoint 3, before the first paid Bedrock call:**
  - Claude states the run size (`--limit 200`) and the estimated cost, and waits for a yes.

## 3.2 Call-budget policy (minimise retries and wasted Meko/LLM calls)

**Retries:**
- LLM client: `max_retries=1` (the SDK default is 2).
  - Retry only on rate limits and connection errors.
  - Never retry 4xx validation errors.
- Malformed LLM output: **one** repair attempt at most, then fall back to the tier-0 rule decision. Logged, never looped.
- Meko searches: **no retries**. A failed search counts as "no evidence", is logged as degraded, and the run continues.
- Meko writes: at most 1 retry, and only on a network error.
- Read-after-write check (`memory_get_by_id`): only for the case that triggers a coordinator decision, once, never polled in a loop.

**Fewer calls by design:**
- The tier-0 filter keeps most events away from LLMs and Meko entirely.
- **Per-round search cache:** an identical query (same account/device/IP, no new writes since) reuses the last result.
- The coordinator runs only when an account's risk **crosses** a threshold or a high-severity signal lands. It doesn't run on every event.
- **Self-consistency (3× decisions) is OFF by default.** It's an opt-in flag used only in a dedicated experiment, because it triples cost on borderline cases.

**Hard caps:**
- Every run takes `--max-llm-calls` and `--max-meko-calls` (defaults sized for `--limit 200`).
- When a cap is hit, the run **stops cleanly** and reports partial metrics, instead of continuing silently.

**Dry run first:**
- `run --dry-run` uses `FakeLLM` plus the local backend to count how many LLM and Meko calls a real run *would* make.
- It prints the estimate before any paid run (this feeds Checkpoint 3).

**Counters in every run summary:**
- LLM calls, retries, tokens, and estimated cost
- Meko calls per tool, and failures

## 4. What gets built now (implementation steps)

### Step A: Doc and scaffold
- Create a **Claude Doc** of this plan for reading end to end (the user asked for it). Save a copy to `docs/PLAN.md`.
- Create a Python package `rta` ("remember the attacker") in the project folder:
  - `pyproject.toml`
  - `.venv`
  - `.gitignore` (covers `.env` and `.venv`)
  - `.env.example`
  - `README.md`
- Dependencies: `anthropic` (with its Bedrock extras / boto3), `mcp` (the official Python MCP client), `pydantic`, `python-dotenv`, `pytest`.
- Check that Python 3.14 installs them cleanly. If not, fall back to a 3.12/3.13 venv.
- Read the claude-api skill's `python/claude-api/README.md` and `tool-use.md` before writing the LLM client.
- **LLM client:**
  - Uses `AnthropicBedrockMantle`.
  - Models are set by env vars, defaulting to `anthropic.claude-haiku-5-5` for both channel agents and coordinator.
  - Effort defaults: channel agents `low`, coordinator `medium`.
  - Structured outputs via `output_config.format`, not forced `tool_choice`.
  - `stop_reason` is checked before reading content.

### Step B: Bank sim and scripted attacker (`src/rta/sim/`)
- `models.py`: Channel, EventType, Event, User, Device, Decision, KillChainStep.
- `population.py`: seeded synthetic users and devices; vault account.
- `normal.py`: normal traffic per user profile.
- `attacks.py`: the 7 families from 2.3 with variants. Each emits events plus sealed labels (attack id, step).
- `bank.py`: state (sessions, locks, pending step-ups, balances, vault) plus attacker-visible outcomes.
- `stream.py`: builds a round of about 2,000 events from a seed. Events and labels are written to separate files under `data/rounds/<seed>/`.

### Step C: Memory layer (`src/rta/memory/`)
- `base.py` defines a `MemoryBackend` interface:
  - `add_signal`
  - `search_signals(account | device | ip)`
  - `get_by_id`
  - `open_case` / `append_case` / `read_case`
  - `record_tokens`
- `local.py`: in-process backend.
  - Used for offline tests.
  - Has a **private-only mode**: each agent sees only its own writes. That's baseline (c), no shared memory.
- `meko.py`: Meko backend.
  - Uses the `mcp` Python client over streamable HTTP to `https://mcp.mekodata.ai/mcp`.
  - Headers: `Authorization: Bearer $MEKO_API_KEY` plus a generic `User-Agent`.
  - Maps the interface onto `memory_add` / `memory_search` / `memory_get_by_id` / `conversation_*` / `track_token_usage`.
  - Counts calls per tool for quota tracking.

### Step D: Blue core (`src/rta/blue/`)
- `rules.py`: tier-0 features and risk score, per-user baseline deviation, escalation threshold.
- `schemas.py`: pydantic `Signal`, `CoordinatorDecision` (decision, stage estimate, predicted next step, evidence ids, rationale).
- `llm.py`:
  - Anthropic client with tool use and validated JSON output, retry then rule fallback, token accounting.
  - Plus `FakeLLM` (deterministic) so tests and dry runs cost nothing.
- `agents/channel.py`: one `ChannelAgent` class configured per channel. Prompt files live in `prompts/`.
- `agents/coordinator.py`: evidence accumulation with decay, stage and next-step estimate, guardrails, self-consistency on borderline cases, trace writing.
- `pipeline.py`:
  - Sim-time-ordered loop: event → rules → router → channel agent → coordinator trigger → decision → bank.
  - Agents interact **only through the memory backend**.

### Step E: Minimal eval and CLI
- `src/rta/eval/metrics.py`: attacks caught before takeover, steps early, false positives / false step-ups, vault breached.
- `src/rta/cli.py`, run as `python -m rta ...`:
  - `generate --seed N`
  - `run --seed N --memory local|local-private|meko --llm fake|bedrock|anthropic --limit K` (prints metrics plus token and Meko call counts)
  - `meko-check`

### Step F: Phase 0 Meko spike (`scripts/meko_spike.py`, plus manual checks through the MCP tools once connected)
- **Read-only first:** list datapacks.
- **Then, with the user's OK,** create the 5 `rta-*` datapacks.
- **In `rta-sandbox`, test:**
  - `memory_add`/`memory_search` with agent_id, run_id and metadata
  - **cross-agent recall** (decides fast path vs. case conversation)
  - read-after-write latency
  - `memory_promote`
  - knowledge base upload and hybrid search
  - `context_search`
  - conversation `reasoning`/`plan` showing in Observe
  - `track_token_usage`
  - self-learning availability
  - entity/graph links
- Results go to `docs/meko-findings.md`, and the backend is adjusted to match.

---

## 5. Verification
- `pytest`:
  - Sim determinism (same seed gives the same events).
  - Every planted attack has labels for each step.
  - Normal traffic produces few tier-0 escalations.
  - Rules fire on the planted chains.
  - The pipeline runs end-to-end with `FakeLLM` plus the local backend.
- **Offline base proof:** `python -m rta run --memory local --llm fake` vs. `--memory local-private`. Shared memory should catch the channel-hopping family earlier.
- **Meko proof (after the user connects):**
  1. `python -m rta meko-check` passes.
  2. A small real run (`--memory meko --llm bedrock --limit 200`, to save quota) writes signals the other agents retrieve.
  3. The decisions appear as traces in the Meko portal's Observe view.
  4. The run prints Meko calls used.
- **User-visible check:** open the Meko portal and confirm memories under 4 different `agent_id`s in `rta-signals`, plus at least one decision trace.
