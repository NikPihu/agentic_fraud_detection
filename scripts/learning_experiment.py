"""Train patterns on seed-7 runs, test on unseen seeds with vs without them (offline, free).
Usage: python scripts/learning_experiment.py [--damp 1.0] [--store data/patterns/experiment.json]"""
import json
import sys
from pathlib import Path

from nemesis.blue.pipeline import BlueConfig
from nemesis.budget import Budget
from nemesis.config import ROOT, Settings
from nemesis.learn.loop import learn
from nemesis.learn.store import PatternStore
from nemesis.runner import run_round
from nemesis.sim.stream import load_round

args = sys.argv[1:]
damp = float(args[args.index("--damp") + 1]) if "--damp" in args else 1.0
store_path = Path(args[args.index("--store") + 1]) if "--store" in args else ROOT / "data" / "patterns" / "experiment.json"
store_path.unlink(missing_ok=True)
store = PatternStore(store_path)

train = []
for suite in ("standard", "stealth"):
    r = run_round(load_round(7, suite=suite), memory_kind="local", llm_provider="fake", settings=Settings(), limit=None,
                  budget=Budget(10**9, 10**9), save=True, fake_damp=damp, run_id=f"train-s7-{suite}-d{damp}")
    train.append(Path(r["out_dir"]))
res = learn(train, store, replay=[(7, "standard"), (7, "stealth")], damp=damp)
print("LEARN:", json.dumps({k: (v if k != "regression" else {"ok": v["ok"], "reasons": v["reasons"]}) for k, v in res.items()
                            if k != "playbooks"}, indent=1))
pats = store.promoted()
print(f"promoted patterns: {len(pats)}")
for p in sorted(pats, key=lambda p: -p.support)[:8]:
    print("  ", p.id, p.family_hint, "|", " > ".join(p.prefix), "=>", p.next, f"(support {p.support}, legit {p.legit_matches})")

print("\nTEST on unseen seeds 11, 23, 42 (damp", damp, ")")
for suite in ("standard", "stealth"):
    for label, cfg in (("no patterns", BlueConfig()), ("learned patterns", BlueConfig(patterns=pats))):
        agg = dict(c=0, n=0, to=0, fs=0, wl=0, early=[], hits=0)
        for seed in (11, 23, 42):
            r = run_round(load_round(seed, suite=suite), memory_kind="local", llm_provider="fake", settings=Settings(),
                          limit=None, budget=Budget(10**9, 10**9), save=False, fake_damp=damp, config=cfg)
            m = r["metrics"]; o = m["overall"]
            agg["c"] += o["caught_before_takeover"]; agg["n"] += o["attacks"]; agg["to"] += o["takeovers"]
            agg["fs"] += m["legit"]["false_step_ups"]; agg["wl"] += m["legit"]["accounts_wrongly_locked"]
            agg["early"].append(o["mean_steps_early"] or 0); agg["hits"] += r["blue"]["pattern_hits"]
        print(f"  {suite:8s} {label:17s} caught {agg['c']}/{agg['n']} takeovers {agg['to']} "
              f"early {sum(agg['early'])/3:.2f} | false step-ups {agg['fs']} wrong locks {agg['wl']} | pattern hits {agg['hits']}")
