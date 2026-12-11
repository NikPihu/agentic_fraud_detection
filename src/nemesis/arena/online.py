"""Online arena: red agents act one step at a time against LIVE blue decisions, interleaved with normal traffic.

Unlike a pre-generated round, every red action happens after red has seen the outcome of the previous one,
so red can adapt. Blue cannot tell red's events from customers'. The bank applies blue's decisions; the arena
(not red) assigns the scored kill-chain step of every action (`referee_step`).

A failed challenge does not end an attacker (it may retry with a new identity); a lock does. Red's team memory
(`shared`) can be loaded from and saved to a JSON file so red learns across runs. The run writes the same
decisions/signals/traces files as a normal round, so blue can learn from arena fights (`nemesis learn`).
"""
from __future__ import annotations

import heapq
import importlib
import inspect
import json
import re
import time
from pathlib import Path

from ..blue.llm import make_llm, price_for
from ..blue.pipeline import BlueConfig, BluePipeline
from ..budget import Budget, BudgetExceeded
from ..config import Settings
from ..eval.metrics import score
from ..runner import RUNS_DIR, make_memory, write_run_files
from ..sim.bank import Bank
from ..sim.models import Event, EventType, Label
from ..sim.stream import build_base
from .red_api import Action, Observation, TargetInfo, referee_step
from .red_examples import AdaptiveRed, ScriptedRed

DAY = 24 * 60
# Black-box red may import only the interface (nemesis.arena.red_api, nemesis.sim.models). Anything else from
# nemesis (blue, memory, learn, eval, runner, bank, ...) would let it read blue's internals in-process.
_ALLOWED = {"nemesis.arena.red_api", "nemesis.sim.models", "nemesis.arena.red_examples",
            "nemesis.arena.red_template"}
_IMPORT_RE = re.compile(r"^\s*(?:from\s+(\.+[\w.]*|nemesis[\w.]*)\s+import|import\s+(nemesis[\w.]*))", re.M)


def load_red(spec: str):
    if spec == "scripted":
        return ScriptedRed
    if spec == "adaptive":
        return AdaptiveRed
    mod, _, cls = spec.partition(":")
    return getattr(importlib.import_module(mod), cls)


def black_box_check(cls) -> list[str]:
    """Imports in the red agent's module that reach past the frozen interface (empty list = black-box)."""
    mod = inspect.getmodule(cls)
    try:
        src = inspect.getsource(mod)
    except (OSError, TypeError):
        return ["<source unavailable>"]
    pkg = (mod.__package__ or "")
    bad = []
    for rel, absolute in _IMPORT_RE.findall(src):
        name = absolute or rel
        if name.startswith("."):   # resolve a relative import against the red module's package
            dots = len(name) - len(name.lstrip("."))
            base = pkg.split(".")[: len(pkg.split(".")) - (dots - 1)] if pkg else []
            name = ".".join([*base, name.lstrip(".")]).strip(".")
        if name.startswith("nemesis") and name not in _ALLOWED:
            bad.append(name)
    return sorted(set(bad))


def tactic(history: list[tuple[str, str]]) -> str:
    """Signature of what an attacker actually got through: the action types that came back "ok", in order."""
    ok, last = [], None
    for typ, out in history:
        if out == "ok" and typ != last:
            ok.append(typ)
            last = typ
    return ">".join(ok) or "-"


def run_arena(*, seed: int, red: str, memory_kind: str, llm_provider: str, settings: Settings, budget: Budget,
              fake_damp: float = 0.0, n_attackers: int = 6, action_budget: int = 40,
              config: BlueConfig | None = None, save: bool = True, red_memory: Path | None = None,
              run_id: str | None = None) -> dict:
    users, history, normal, rng = build_base(seed)
    n_days = 7
    run_id = run_id or f"arena-s{seed}-{red.split(':')[-1]}-{memory_kind}-{llm_provider}-{time.strftime('%Y%m%d-%H%M%S')}"
    memory = make_memory(memory_kind, budget, run_id, settings)
    llm = make_llm(llm_provider, budget, settings.aws_region, fake_damp)
    budget.price_in_per_m, budget.price_out_per_m = price_for(settings.coordinator_model)
    blue = BluePipeline(history, memory, llm, settings.channel_model, settings.coordinator_model, config)
    bank = Bank({}, [], retry=True)

    RedCls = load_red(red)
    leaks = black_box_check(RedCls)
    shared: dict = {}
    if red_memory and Path(red_memory).exists():
        shared = json.loads(Path(red_memory).read_text(encoding="utf-8"))
    pool = [u for u in users if not u.is_vault and not u.lost_phone]
    rng.shuffle(pool)
    targets = [next(u for u in users if u.is_vault)] + pool[: n_attackers - 1]
    queue: list = []
    order = 0
    for e, lab in normal:
        heapq.heappush(queue, (e.t, order, "normal", (e, lab))); order += 1
    agents = {}
    for i, u in enumerate(targets):
        agent = RedCls()
        info = TargetInfo(u.account, u.home_city, u.login_hours, u.typical_amount, u.is_vault)
        agent.start(info, rng, shared)
        aid = f"red-{i:02d}"
        agents[aid] = {"agent": agent, "target": info, "account": u.account, "left": action_budget, "history": [],
                       "last": None, "done": False, "logged_in": False, "intent_mismatch": 0}
        heapq.heappush(queue, (rng.randint(0, 3 * DAY), order, "turn", (aid, "start"))); order += 1

    seq, processed, stopped_early = 0, set(), None

    def execute(e: Event, lab: Label) -> str:
        nonlocal seq
        e.seq = lab.seq = seq; seq += 1
        bank.register(e, lab)
        processed.add(e.seq)
        if not bank.is_live(e) or bank.pre_declined(e):
            return "declined"
        d = blue.handle(e)
        out = bank.apply(e, d)
        blue.feedback(e, d, out)
        return out

    try:
        while queue:
            t, _, kind, payload = heapq.heappop(queue)
            if t >= n_days * DAY:
                break
            if kind == "normal":
                execute(*payload)
            elif kind == "turn":
                aid, outcome = payload
                st = agents[aid]
                if st["done"]:
                    continue
                if st["left"] <= 0 or outcome == "declined" and st["account"] in bank.locked:
                    st["done"] = True
                    continue
                act: Action | None = st["agent"].act(Observation(t, outcome, st["last"], st["left"], list(st["history"])))
                if act is None:
                    st["done"] = True
                    continue
                heapq.heappush(queue, (t + max(0, int(act.wait)), order, "exec", (aid, act))); order += 1
            else:  # exec
                aid, act = payload
                st = agents[aid]
                st["left"] -= 1
                step = referee_step(act, st["target"], st["logged_in"])
                if int(act.step) and int(act.step) != int(step):
                    st["intent_mismatch"] += 1
                e = Event(seq=-1, t=t, account=st["account"], type=act.type, device=act.device, ip=act.ip,
                          city=act.city, amount=max(0.0, act.amount), payee=act.payee, text=act.text)
                lab = Label(seq=-1, actor="attacker", attack_id=aid, family=f"arena_{st['agent'].name}", step=int(step))
                outcome = execute(e, lab)
                if outcome == "ok" and act.type == EventType.LOGIN_SUCCESS:
                    st["logged_in"] = True
                st["last"] = act
                st["history"].append((act.type.value, outcome))
                heapq.heappush(queue, (t, order, "turn", (aid, outcome))); order += 1
    except BudgetExceeded as exc:
        stopped_early = str(exc)
    finally:
        memory.close()

    per = {}
    for aid, st in agents.items():
        a = bank.attacks.get(aid)
        per[aid] = {"account": st["account"], "vault": st["target"].is_vault,
                    "actions_used": action_budget - st["left"], "reached": a.reached if a else 0,
                    "first_stopped_at": a.stopped_at if a else None, "first_stopped_by": a.stopped_by if a else None,
                    "challenges": a.challenges if a else 0, "locked": st["account"] in bank.locked,
                    "breach": bool(a and a.completed), "tactic": tactic(st["history"]),
                    "intent_mismatches": st["intent_mismatch"], "history": st["history"]}
    n = max(1, len(per))
    res = {"run_id": run_id, "seed": seed, "red": red, "memory": memory_kind, "llm": llm_provider,
           "blue_config": blue.cfg.label(), "black_box": not leaks, "black_box_violations": leaks,
           "stopped_early": stopped_early,
           "breaches": sum(p["breach"] for p in per.values()), "vault_breached": bank.stats.vault_breached,
           "mean_depth": round(sum(p["reached"] for p in per.values()) / n, 2),
           "distinct_tactics": len({p["tactic"] for p in per.values()}),
           "challenges": sum(p["challenges"] for p in per.values()),
           "locks": sum(p["locked"] for p in per.values()),
           "red_team_memory": shared, "attackers": per, "metrics": score(bank, processed),
           "blue": blue.stats(), "budget": budget.summary()}
    if red_memory:
        Path(red_memory).parent.mkdir(parents=True, exist_ok=True)
        Path(red_memory).write_text(json.dumps(shared, indent=1, default=str), encoding="utf-8")
    if save:
        out = RUNS_DIR / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "arena.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        write_run_files(out, blue, bank)
        res["out_dir"] = str(out)
    return res
