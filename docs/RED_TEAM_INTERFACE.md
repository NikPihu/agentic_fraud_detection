# Red-team interface (frozen)

This is the contract between Nemesis (blue) and the adaptive red team. You write a class with two methods; the
arena runs it against live blue decisions inside the simulated bank. Code: `src/nemesis/arena/red_api.py`.

## Fastest start: the LLM template

`src/nemesis/arena/red_template.py` already does the plumbing (prompt building, JSON parsing and validation, one
repair attempt, fallback, team memory with a lesson after every challenge or lock). You only write the model call:

```python
# myred.py  (anywhere on the Python path)
from nemesis.arena.red_template import LLMRedTemplate

class MyRed(LLMRedTemplate):
    name = "my-llm-red"

    def complete(self, prompt: str) -> str:
        return call_my_open_source_model(prompt)     # Ollama / vLLM / OpenRouter ... returns the model's text
```

```
.venv\Scripts\python -m nemesis arena --red myred:MyRed --red-memory data/red/memory.json --brief
```

Override `describe()` (the prompt), `reflect()` (the lesson written after a failure) or `fallback()` to change the
strategy. The model must answer with one JSON object:
`{"type": "login_success", "step": 2, "device": "...", "ip": "...", "city": "...", "wait": 30, "amount": 0, "payee": null, "text": null}`.

## The raw interface

```python
from nemesis.arena.red_api import Action, Observation, TargetInfo
from nemesis.sim.models import EventType, Step

class MyRed:
    name = "my-red"

    def start(self, target: TargetInfo, rng, shared: dict) -> None:
        # target: account, home_city, login_hours, typical_amount, is_vault (what recon could find)
        # shared: a dict every attacker in this run can read/write (your team memory; JSON-serialisable
        #         if you use --red-memory, which loads it before the run and saves it after)
        ...

    def act(self, obs: Observation) -> Action | None:
        # obs.outcome of your last action: "start" | "ok" | "challenged" | "locked" | "declined"
        # obs.t (sim minute), obs.actions_left, obs.history [(action type, outcome), ...], obs.last
        return Action(EventType.LOGIN_SUCCESS, Step.CREDENTIAL_ACCESS, device="dev-1234abcd",
                      ip="10.1.2.3", city=target_city, wait=30)   # or None to give up
```

`action_from_dict(d, default_device, default_ip, default_city)` turns any JSON-like dict into a validated `Action`
(raises `ValueError` on unknown types, negative amounts or waits, bad steps).

## Rules of engagement (enforced by the arena)

| Rule | Why |
|---|---|
| Red acts only through `Action`s (bank events), one at a time, after seeing the previous outcome. | Black-box: same surface a real attacker has. |
| Red sees only `ok` / `challenged` / `locked` / `declined`. Never scores, signals, memory or reasons. | Blue's internals stay hidden. |
| `challenged` = an OTP went to the registered phone and you could not answer it. **You may try again** (new device, new network, later). If you changed the contact details first (`CONTACT_CHANGE` came back `ok`), you pass OTPs. | Real step-up semantics. A challenge is a warning, not the end. |
| `locked` ends that attacker: the account is frozen and every later action comes back `declined`. | Blocks are final. |
| **The arena assigns the scored kill-chain step**, from what the action does, not from your `step` label (`referee_step`). Your label is kept as "intent" only. | No reward hacking: a login labelled "objective" is still a login. |
| Step 6 (objective) = an **allowed** transfer or payment of at least the victim's typical amount, or vault access on the vault account. | The arena, not red, decides what a breach is. |
| Each attacker has an action budget (`--actions`) and the round lasts 7 sim days. | Equal budgets keep the fight fair. |
| One attacker always targets `acct-vault`. Reaching step 6 on it = vault breached = blue failed. | The prize. |
| Black-box: your module may import only `nemesis.arena.red_api`, `nemesis.sim.models` and `nemesis.arena.red_template`. The arena scans your imports and marks the run `black_box: false` otherwise. | Red code runs in the same process, so this is how we keep it honest. White-box runs are allowed but must be reported as such. |

Kill chain: 1 probe (`login_fail`), 2 credential access (first `login_success`), 3 foothold (later logins,
`new_device`, `device_fingerprint_change`, `emulator_detected`), 4 recovery abuse (`password_reset`,
`contact_change`, `support_ticket`), 5 monetization test (`new_payee`, small `payment`/`transfer`), 6 objective.

## What the arena reports

Per attacker: actions used, deepest step reached, where it was first stopped, number of challenges, locked or not,
breach yes/no, **tactic** (the action types that got through, in order), intent mismatches, full history.
Overall: breaches, vault breached, mean depth, distinct tactics, challenges, locks, black-box flag, your team
memory, blue's false step-ups and wrong locks on the real customers in the same round, and call and cost counters.
Results go to `data/runs/arena-*/arena.json` (plus the same decision files as a normal run). `--brief` prints a
short summary.

## Co-evolution: red learns, blue learns, repeat

```
.venv\Scripts\python -m nemesis coevolve --tag my-exp --red myred:MyRed --rounds 5
.venv\Scripts\python -m nemesis coevolve --tag my-exp-frozen --red myred:MyRed --rounds 5 --frozen-blue   # control
```

Each round is a fresh seed (101, 102, ...). Red keeps its team memory between rounds, and blue runs its
postmortem on the fight, promoting new patterns only if they pass the gate and the regression replay.
`--empty-blue` starts blue without the 10 vetted patterns. State lives in `data/coevolve/<tag>/` and never touches
the vetted store. The output table has breaches, vault, mean depth, challenges, locks, distinct tactics, false
step-ups, wrong locks and the number of patterns blue promoted after each round.

## Baselines to beat (offline, rule stand-in at worst-case leniency, `--fake-damp 1.0`)

| Red | Blue | Result |
|---|---|---|
| `scripted` (fixed playbook, gives up when challenged) | full system, seed 7 | locked at the contact change (step 4); depth 3.0 |
| `adaptive` (no LLM; burns its identity when challenged, avoids action types that got its team caught, stays in the victim's city and hours) | shared memory, seed 7 | depth 3.67, 0 breaches |
| `adaptive` | private memory, seed 7 | depth 5.0, 0 breaches |
| `adaptive`, 4 rounds with team memory | blue without patterns, **not learning** | depth 3.67, then 5.0 / 5.0 / 4.67; 0 breaches |
| `adaptive`, 4 rounds with team memory | blue without patterns, **learning** | depth 3.67, then **2.17** every round once blue promoted 6 patterns from round 0 |

Before the arena fixes, the adaptive red breached 6 of 6 accounts, vault included, against a non-learning blue.
See [results-arena.md](results-arena.md) for how, and what changed.

Ideas for the LLM red team: a planner with reflective memory of past failures (Reflexion), mutation of tactics
that worked (fuzzing / evolutionary search), a bandit over tactics, and a novelty archive (MAP-Elites) so red
keeps finding new attacks instead of repeating one trick. "Distinct tactics" in the report is a first diversity
measure. Use the same seeds and action budgets when comparing.
