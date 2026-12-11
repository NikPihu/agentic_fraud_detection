"""Offline shared-vs-private comparison. Usage: python scripts/compare_memory.py [seed ...] [--damp 0.15]"""
import sys

from nemesis.budget import Budget
from nemesis.config import Settings
from nemesis.runner import run_round
from nemesis.sim.stream import load_round

args = sys.argv[1:]
damp = 0.0
if "--damp" in args:
    i = args.index("--damp"); damp = float(args[i + 1]); del args[i:i + 2]
for seed in [int(a) for a in args] or [7]:
    for mem in ("local", "local-private"):
        r = run_round(load_round(seed), memory_kind=mem, llm_provider="fake", settings=Settings(), limit=None,
                      budget=Budget(10**9, 10**9), save=False, fake_damp=damp)
        m = r["metrics"]; o = m["overall"]; lg = m["legit"]
        fam = {f: f"{v['caught_before_takeover']}/{v['takeovers']}" for f, v in m["by_family"].items()}
        print(f"seed {seed:>3} {mem:14s} caught {o['caught_before_takeover']}/{o['attacks']} takeovers {o['takeovers']} "
              f"early {o['mean_steps_early']} vault {m['vault_breached']} | false step-ups {lg['false_step_ups']} "
              f"wrong locks {lg['accounts_wrongly_locked']} | esc {r['blue']['escalated_events']} | {fam}")
