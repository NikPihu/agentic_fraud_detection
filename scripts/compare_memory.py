import sys
from nemesis.runner import run_round
from nemesis.sim.stream import load_round
from nemesis.config import Settings
from nemesis.budget import Budget
seed=int(sys.argv[1]) if len(sys.argv)>1 else 7
for mem in ("local","local-private"):
    r = run_round(load_round(seed), memory_kind=mem, llm_provider="fake", settings=Settings(), limit=None, budget=Budget(10**9,10**9), save=(mem=="local"))
    m=r["metrics"]; o=m["overall"]
    print(f"{mem:14s} caught {o['caught_before_takeover']}/{o['attacks']} takeovers {o['takeovers']} early {o['mean_steps_early']} vault_breached {m['vault_breached']} | legit {m['legit']} | esc {r['blue']['escalated_events']} coord {r['blue']['coordinator_calls']} mem {r['budget']['memory_calls_total']}")
    print("   ", {f:(v["caught_before_takeover"],v["takeovers"],v["mean_steps_early"]) for f,v in m["by_family"].items()})
