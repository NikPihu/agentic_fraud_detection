import sys
from nemesis.blue.pipeline import BlueConfig
from nemesis.budget import Budget
from nemesis.config import Settings
from nemesis.runner import run_round
from nemesis.sim.stream import load_round
seeds=[int(x) for x in sys.argv[1].split(",")]; damp=float(sys.argv[2]); suite=sys.argv[3] if len(sys.argv)>3 else "standard"
cfgs={"rules-only":("local",BlueConfig(policy="rules-only")),
      "private":("local-private",BlueConfig(verifier=False,ring_hunter=False)),
      "shared":("local",BlueConfig(verifier=False,ring_hunter=False)),
      "shared+verifier":("local",BlueConfig(ring_hunter=False)),
      "shared+ring":("local",BlueConfig(verifier=False)),
      "shared+both":("local",BlueConfig())}
for name,(mem,cfg) in cfgs.items():
    tot=dict(c=0,n=0,to=0,fs=0,fl=0,early=[],ring=0,ringn=0,mem=0)
    for s in seeds:
        r=run_round(load_round(s,suite=suite),memory_kind=mem,llm_provider="fake",settings=Settings(),limit=None,budget=Budget(10**9,10**9),save=False,fake_damp=damp,config=cfg)
        m=r["metrics"];o=m["overall"]
        tot["c"]+=o["caught_before_takeover"];tot["n"]+=o["attacks"];tot["to"]+=o["takeovers"]
        tot["fs"]+=m["legit"]["false_step_ups"];tot["fl"]+=m["legit"]["accounts_wrongly_locked"]
        if o["mean_steps_early"] is not None: tot["early"].append(o["mean_steps_early"])
        rg=m["by_family"].get("ring",{});tot["ring"]+=rg.get("caught_before_takeover",0);tot["ringn"]+=rg.get("attacks",0)
        tot["mem"]+=r["budget"]["memory_calls_total"]
    print(f"{name:16s} caught {tot['c']}/{tot['n']} takeovers {tot['to']} early {sum(tot['early'])/len(tot['early']):.2f} ring {tot['ring']}/{tot['ringn']} | false step-ups {tot['fs']} wrong locks {tot['fl']} | mem calls {tot['mem']}")
