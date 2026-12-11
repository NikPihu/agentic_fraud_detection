# Meko findings (Phase 0, live server)

First checked read-only against `https://mcp.mekodata.ai/mcp` with the API key from `.env`.

| Finding | Consequence for our design |
|---|---|
| Server exposes **63 tools** (docs list 32): extra `project_*`, `datapack_share*`, `amp_*` (compute/cluster). | `project_*` can group our 5 datapacks; `amp_*` ignored. |
| Almost every tool **requires `conversation_id`**, including `datapack_list`, `memory_add`, `memory_search`, `memory_get_by_id`. | Each run opens one *run conversation*; admin calls open a small setup conversation. |
| `memory_search` is **cross-agent**: results are scoped by datapack + user, not `agent_id`. | Shared memory works natively. The private-memory baseline filters by `agent_id` locally. |
| `memory_add.run_id` is **trace metadata only** and is not stored on the row. The row's filterable tag is its `conversation_id`. `memory_search(run_id=<conversation id>)` scopes to it. | Signals are written under the run conversation and searched with `run_id=<run conversation id>`, so old runs never pollute a new one. Cross-run recall (learning phase) omits it. |
| `agent_id` on `memory_add` picks an isolated vector collection. | One `agent_id` per blue agent, so the portal shows memories per agent. |
| `metadata` fields are **JSON strings**, not objects. | Serialised with `json.dumps`. |
| `conversation_add_message` takes `reasoning` and `plan`. `track_token_usage` hangs off a conversation. | Every coordinator decision is a case-conversation turn (trace), and LLM tokens are attached to it. |


## Sandbox spike (Dec 11, `scripts/meko_spike.py`, 20 Meko calls)

Datapacks created: `rta-sandbox` (e9ced73c-…) and `rta-signals` (6632ce70-…). The other three are not created yet.

| Check | Result | Consequence |
|---|---|---|
| `datapack_list` / `datapack_create` response keys | `datapack_id`, `datapack_name` (not `id`/`name`). Duplicate names return `CONFLICT`. | Lookup by name first, create only if missing; never a duplicate. |
| Read-after-write | All 3 signals were searchable in the very first search right after the writes (about 1.5 s per write). | No polling needed; the planned `get_by_id` check before a decision can stay off. |
| Verbatim text | 3/3 structured signal lines came back **unchanged** and parsed. `metadata` comes back as a dict. Hits carry `score`, `agent_id`, `created_at`. | Our parser and local time-ordering are safe. |
| Cross-agent recall | One search returned memories from login-, device- and support-agent. | Shared memory is native, so the fast path works and the case-conversation fallback is not needed. |
| Run scoping | Same query scoped to another conversation (`run_id=<conversation id>`): **0 hits**. | Runs can't contaminate each other. |
| `memory_get_by_id` | Works; needs `conversation_id`. | Used for trace evidence links. |
| `conversation_add_message` | `plan` must be a **list of strings** (a string fails validation). `reasoning` is a string. | Backend splits the plan on `;`. |
| `track_token_usage` | `{"recorded": true}`. | Tokens attached to each case trace. |
| Knowledge base | Upload is a presigned S3 **POST** (form fields) → HTTP 204. Indexing `completed` within about 12 s. Hybrid `knowledgebase_search` returned the playbook chunk. | Playbooks datapack is viable. |
| `context_search` | One call returns labelled buckets (`memory`, `knowledge_base`, `conversation`). KB bucket was empty for an account-id query; memory bucket had all 3. | Use it for the coordinator's "past patterns" lookup later; KB matching needs natural-language queries. |
| Self-learning | `selflearning_status` available (quality, to-dos). | Can show context quality in the demo. |
| Latency | About 1.2–2.2 s per call. | A full 2,000-event round (~550 calls) takes about 14 min sequentially. |

Not tested yet: `memory_promote` (one-way, so left for the learning phase), `artifact_put`.

## First pipeline run on real Meko

`python -m nemesis run --seed 7 --memory meko --llm fake --limit 200` → 27 Meko calls, 0 failures, 0 degraded. Decisions are **identical** to the local backend on the same events: 2 of 2 attacks stopped at step 3, 1 false step-up. Trace evidence was retrieved from Meko across agents.

## First paid run (gpt-oss-120b on Bedrock + Meko)

`python -m nemesis run --seed 7 --memory meko --llm converse --limit 200 --max-llm-calls 30 --max-meko-calls 60`

- 12 LLM calls, 0 retries, 0 repairs, 0 rule fallbacks. 9.5K input / 2.3K output tokens, about $0.003.
- 27 Meko calls, 0 failures, plus 2 `track_token_usage` observations on the case traces.
- 2 of 2 attacks (both trust poisoning) stopped at step 3 by an LLM step-up. 0 false step-ups, against 1 in the rules-only run on the same events.
- The LLM rationales cite the other agent's Meko memory ids, name the kill-chain stage, predict "recovery abuse" next, and explain why a step-up is still safe (contact details not yet changed).

## Learned patterns and playbooks in Meko (Dec 11)

Datapacks created: `rta-patterns` (23630b68-…) and `rta-playbooks` (80715b02-…). All four `rta-*` packs in use
were looked up by name first; none was ever recreated.

| Check | Result | Consequence |
|---|---|---|
| `memory_add` ×10 then one `memory_promote(memory_ids=[…])` | All 10 promoted. Promotion moves memories out of the agent's mem0 store into the datapack's knowledge base + promoted collection. One-way. | Only patterns that passed the gate **and** the regression replay are pushed. |
| `memory_get_all(promoted=True)` | List is under `promoted_memories`; the text is in `data` (not `memory`). Each row carries `promoted_to_kb_at`. | Parser updated; the 10 patterns round-trip with identical ids. |
| Playbook upload (5 markdown files) | Presigned POST → HTTP 204; all 5 `completed` on the single status check 15 s later. | No polling loop needed for small documents. |
| Call cost of a learning push | about 30 Meko calls for 10 patterns + 5 playbooks. | Cheap relative to a round. |
