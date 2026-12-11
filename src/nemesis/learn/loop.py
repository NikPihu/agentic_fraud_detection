"""The learning loop between rounds: postmortem -> gate -> promote -> regression replay (-> rollback).

Regression replay re-runs earlier rounds offline (free: rules stand in for the LLM, local memory) with and
without the newly promoted patterns. If they cost a catch, allow a takeover, or add more than
MAX_EXTRA_FALSE_STEP_UPS false step-ups per round, the new patterns are rolled back.
"""
from __future__ import annotations

from pathlib import Path

from ..blue.patterns import Pattern
from ..blue.pipeline import BlueConfig
from ..budget import Budget
from ..config import Settings
from ..runner import run_round
from ..sim.stream import load_round
from .postmortem import extract, gate, playbook_markdown
from .store import PatternStore, write_playbooks

MAX_EXTRA_FALSE_STEP_UPS = 2


def _offline(seed: int, suite: str, patterns: list[Pattern], damp: float) -> dict:
    res = run_round(load_round(seed, suite=suite), memory_kind="local", llm_provider="fake", settings=Settings(),
                    limit=None, budget=Budget(10**9, 10**9), save=False, fake_damp=damp,
                    config=BlueConfig(patterns=patterns))
    m = res["metrics"]
    return {"caught": m["overall"]["caught_before_takeover"], "takeovers": m["overall"]["takeovers"],
            "early": m["overall"]["mean_steps_early"] or 0.0, "false_step_ups": m["legit"]["false_step_ups"],
            "wrong_locks": m["legit"]["accounts_wrongly_locked"]}


def regression(store: PatternStore, fresh: list[Pattern], replay: list[tuple[int, str]], damp: float) -> dict:
    before_set = [p for p in store.promoted() if p not in fresh]
    report = {"rounds": [], "ok": True, "reasons": []}
    for seed, suite in replay:
        b = _offline(seed, suite, before_set, damp)
        a = _offline(seed, suite, before_set + fresh, damp)
        report["rounds"].append({"seed": seed, "suite": suite, "before": b, "after": a})
        if a["takeovers"] > b["takeovers"]:
            report["reasons"].append(f"seed {seed}/{suite}: takeovers {b['takeovers']} -> {a['takeovers']}")
        if a["caught"] < b["caught"]:
            report["reasons"].append(f"seed {seed}/{suite}: caught {b['caught']} -> {a['caught']}")
        if a["false_step_ups"] > b["false_step_ups"] + MAX_EXTRA_FALSE_STEP_UPS:
            report["reasons"].append(f"seed {seed}/{suite}: false step-ups {b['false_step_ups']} -> {a['false_step_ups']}")
        if a["wrong_locks"] > b["wrong_locks"]:
            report["reasons"].append(f"seed {seed}/{suite}: wrong locks {b['wrong_locks']} -> {a['wrong_locks']}")
    report["ok"] = not report["reasons"]
    return report


def learn(run_dirs: list[Path], store: PatternStore, replay: list[tuple[int, str]], damp: float = 1.0,
          playbook_dir: Path | None = None) -> dict:
    candidates = gate(extract(run_dirs[0]) if len(run_dirs) == 1 else
                      [p for d in run_dirs for p in extract(d)], run_dirs)
    fresh = store.merge(candidates)
    rejected = [p for p in candidates if p.status == "rejected"]
    reg = regression(store, fresh, replay, damp) if fresh else {"ok": True, "rounds": [], "reasons": []}
    if not reg["ok"]:
        store.rollback([p.id for p in fresh], "; ".join(reg["reasons"]))
    store.note("learn", runs=[d.name for d in run_dirs], candidates=len(candidates), promoted=len(fresh),
               rejected=len(rejected), regression_ok=reg["ok"])
    docs = playbook_markdown(store.promoted())
    files = write_playbooks(docs, playbook_dir)
    store.save()
    return {"candidates": len(candidates), "promoted": [p.id for p in fresh] if reg["ok"] else [],
            "rejected": len(rejected), "rolled_back": [] if reg["ok"] else [p.id for p in fresh],
            "regression": reg, "playbooks": [str(f) for f in files], "store_total_promoted": len(store.promoted())}
