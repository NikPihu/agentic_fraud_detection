"""Multi-seed evaluation: every baseline/ablation on every suite, aggregated into one markdown + JSON report.

Offline by default (rules stand in for the LLM, local memory): free and reproducible. `damp` = 1.0 gives the
worst case a real LLM is allowed under the guardrails; 0 gives rule-level judgement.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

from ..blue.patterns import Pattern
from ..blue.pipeline import BlueConfig
from ..budget import Budget
from ..config import ROOT, Settings
from ..runner import run_round
from ..sim.stream import load_round

EVAL_DIR = ROOT / "data" / "eval"


def configs(patterns: list[Pattern]) -> dict[str, tuple[str, BlueConfig]]:
    c = {
        "(a) rules only": ("local", BlueConfig(policy="rules-only")),
        "(c) private memory": ("local-private", BlueConfig(verifier=False, ring_hunter=False)),
        "(d) shared memory": ("local", BlueConfig(verifier=False, ring_hunter=False)),
        "(d) + verifier + ring-hunter": ("local", BlueConfig()),
    }
    if patterns:
        c["(e) + learned patterns"] = ("local", BlueConfig(patterns=patterns))
    return c


def evaluate(seeds: list[int], suites: list[str], damp: float, patterns: list[Pattern] | None = None) -> dict:
    out: dict = {"seeds": seeds, "suites": suites, "damp": damp, "rows": {}, "families": {}}
    for suite in suites:
        for name, (mem, cfg) in configs(patterns or []).items():
            agg = defaultdict(float)
            early, fam = [], defaultdict(lambda: defaultdict(int))
            for seed in seeds:
                r = run_round(load_round(seed, suite=suite), memory_kind=mem, llm_provider="fake", settings=Settings(),
                              limit=None, budget=Budget(10**9, 10**9), save=False, fake_damp=damp, config=cfg)
                m, o = r["metrics"], r["metrics"]["overall"]
                agg["attacks"] += o["attacks"]; agg["caught"] += o["caught_before_takeover"]
                agg["takeovers"] += o["takeovers"]; agg["vault_breaches"] += int(m["vault_breached"])
                agg["false_step_ups"] += m["legit"]["false_step_ups"]; agg["wrong_locks"] += m["legit"]["accounts_wrongly_locked"]
                agg["legit_events"] += m["legit"]["events"]
                agg["memory_calls"] += r["budget"]["memory_calls_total"]; agg["llm_calls"] += r["blue"]["est_llm_calls_if_real"]
                early.append(o["mean_steps_early"] or 0.0)
                for f, v in m["by_family"].items():
                    fam[f]["attacks"] += v["attacks"]; fam[f]["caught"] += v["caught_before_takeover"]
                    fam[f]["takeovers"] += v["takeovers"]
            n = len(seeds)
            out["rows"][f"{suite}|{name}"] = {
                **{k: int(v) for k, v in agg.items()}, "steps_early": round(sum(early) / n, 2),
                "memory_calls_per_round": round(agg["memory_calls"] / n), "llm_calls_per_round": round(agg["llm_calls"] / n)}
            out["families"][f"{suite}|{name}"] = {f: dict(v) for f, v in fam.items()}
    return out


def to_markdown(res: dict, title: str = "Offline evaluation") -> str:
    lines = [f"# {title}", "",
             f"Seeds {', '.join(map(str, res['seeds']))}; LLM stand-in damp={res['damp']} "
             f"({'worst case allowed by guardrails' if res['damp'] >= 1 else 'rule-level judgement'}). "
             "All numbers summed over seeds except steps early (mean of per-seed means) and per-round call counts.", ""]
    for suite in res["suites"]:
        lines += [f"## {suite} suite", "",
                  "| Config | Stopped before takeover | Takeovers | Steps early | Vault breaches | False step-ups | Wrong locks | Memory calls / round | LLM calls / round |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for key, r in res["rows"].items():
            s, name = key.split("|", 1)
            if s != suite:
                continue
            lines.append(f"| {name} | {r['caught']}/{r['attacks']} | {r['takeovers']} | {r['steps_early']} | "
                         f"{r['vault_breaches']} | {r['false_step_ups']} | {r['wrong_locks']} | "
                         f"{r['memory_calls_per_round']} | {r['llm_calls_per_round']} |")
        fams = sorted({f for k, v in res["families"].items() if k.startswith(suite + "|") for f in v})
        names = [k.split("|", 1)[1] for k in res["rows"] if k.startswith(suite + "|")]
        lines += ["", "Stopped / attacks by family:", "", "| Family | " + " | ".join(names) + " |",
                  "|---|" + "---|" * len(names)]
        for f in fams:
            cells = []
            for nm in names:
                v = res["families"][f"{suite}|{nm}"].get(f, {})
                cells.append(f"{v.get('caught', 0)}/{v.get('attacks', 0)}")
            lines.append(f"| {f} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def save(res: dict, md: str) -> Path:
    d = EVAL_DIR / time.strftime("%Y%m%d-%H%M%S")
    d.mkdir(parents=True, exist_ok=True)
    (d / "report.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (d / "report.md").write_text(md, encoding="utf-8")
    return d
