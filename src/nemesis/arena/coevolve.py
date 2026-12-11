"""Co-evolution: red and blue take turns learning, round after round.

Each round:
  1. arena fight on a fresh seed: red (with its team memory from earlier rounds) vs blue (with the patterns it has
     vetted so far),
  2. red's memory is saved (red learns),
  3. blue runs its postmortem on the fight: extract -> gate -> promote -> regression replay (blue learns).

Everything is kept in data/coevolve/<tag>/ (its own pattern store and playbooks), so experiments never touch
the vetted store in data/patterns/. The table answers: does red's depth go up as it learns, and does blue
push it back down after it learns (time-to-patch)?
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..blue.pipeline import BlueConfig
from ..budget import Budget
from ..config import ROOT, Settings
from ..learn.loop import learn
from ..learn.store import STORE, PatternStore
from .online import run_arena

COEVO_DIR = ROOT / "data" / "coevolve"


def coevolve(*, tag: str, red: str, rounds: int, base_seed: int = 101, memory_kind: str = "local",
             llm_provider: str = "fake", fake_damp: float = 1.0, n_attackers: int = 6, action_budget: int = 40,
             blue_learns: bool = True, start_from_vetted: bool = True, replay: list[tuple[int, str]] | None = None,
             settings: Settings | None = None, budget_factory=None) -> dict:
    settings = settings or Settings()
    replay = replay if replay is not None else [(7, "standard"), (7, "stealth")]
    root = COEVO_DIR / tag
    root.mkdir(parents=True, exist_ok=True)
    store_path, red_mem = root / "store.json", root / "red_memory.json"
    if not store_path.exists() and start_from_vetted and STORE.exists():
        shutil.copy(STORE, store_path)
    store = PatternStore(store_path)
    rows = []
    for i in range(rounds):
        seed = base_seed + i
        budget = budget_factory() if budget_factory else Budget(10**9, 10**9)
        cfg = BlueConfig(patterns=store.promoted())
        res = run_arena(seed=seed, red=red, memory_kind=memory_kind, llm_provider=llm_provider, settings=settings,
                        budget=budget, fake_damp=fake_damp, n_attackers=n_attackers, action_budget=action_budget,
                        config=cfg, red_memory=red_mem, run_id=f"coevo-{tag}-r{i:02d}")
        row = {"round": i, "seed": seed, "blue_patterns": len(cfg.patterns or []),
               "breaches": res["breaches"], "vault_breached": res["vault_breached"], "mean_depth": res["mean_depth"],
               "challenges": res["challenges"], "locks": res["locks"], "distinct_tactics": res["distinct_tactics"],
               "false_step_ups": res["metrics"]["legit"]["false_step_ups"],
               "wrong_locks": res["metrics"]["legit"]["accounts_wrongly_locked"],
               "pattern_hits": res["blue"]["pattern_hits"], "black_box": res["black_box"], "run": res["run_id"]}
        if blue_learns:
            lr = learn([Path(res["out_dir"])], store, replay, damp=fake_damp, playbook_dir=root / "playbooks")
            row.update(blue_promoted=len(lr["promoted"]), blue_rolled_back=len(lr["rolled_back"]))
        rows.append(row)
    out = {"tag": tag, "red": red, "memory": memory_kind, "llm": llm_provider, "fake_damp": fake_damp,
           "blue_learns": blue_learns, "rounds": rows}
    (root / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (root / "summary.md").write_text(to_markdown(out), encoding="utf-8")
    out["dir"] = str(root)
    return out


def to_markdown(res: dict) -> str:
    lines = [f"# Co-evolution `{res['tag']}`: red `{res['red']}` vs blue ({res['memory']}, llm {res['llm']}, "
             f"damp {res['fake_damp']}, blue learns: {res['blue_learns']})", "",
             "| Round | Seed | Blue patterns | Breaches | Vault | Mean depth | Challenges | Locks | Tactics | "
             "False step-ups | Wrong locks | Promoted after |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["rounds"]:
        lines.append(f"| {r['round']} | {r['seed']} | {r['blue_patterns']} | {r['breaches']} | "
                     f"{'BREACHED' if r['vault_breached'] else 'safe'} | {r['mean_depth']} | {r['challenges']} | "
                     f"{r['locks']} | {r['distinct_tactics']} | {r['false_step_ups']} | {r['wrong_locks']} | "
                     f"{r.get('blue_promoted', '-')} |")
    if not all(r["black_box"] for r in res["rounds"]):
        lines += ["", "**Warning:** the red agent imports blue internals; these results are white-box."]
    return "\n".join(lines) + "\n"
