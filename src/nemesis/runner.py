"""Arena loop: stream events through blue, apply decisions in the bank, score against sealed labels."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .blue.llm import make_llm, price_for
from .blue.pipeline import BluePipeline
from .budget import Budget, BudgetExceeded
from .config import DATAPACKS, ROOT, Settings
from .eval.metrics import score
from .memory.local import LocalMemory
from .sim.bank import Bank
from .sim.models import Round

RUNS_DIR = ROOT / "data" / "runs"


def make_memory(kind: str, budget: Budget, run_id: str, settings: Settings):
    shared = not kind.endswith("-private")
    if kind.startswith("local"):
        return LocalMemory(budget, run_id, shared)
    if kind.startswith("meko"):
        from .memory.meko import MekoClient, MekoMemory, MekoError
        client = MekoClient(settings.meko_url, settings.meko_api_key)
        pack = find_datapack(client, DATAPACKS["signals"])
        if not pack:
            client.close()
            raise MekoError(f"datapack '{DATAPACKS['signals']}' not found; create it first (asks before creating)")
        return MekoMemory(budget, run_id, shared, client, pack)
    raise ValueError(kind)


def find_datapack(client, name: str) -> str | None:
    from .memory.meko import _find_list
    res = client.call("datapack_list", {"conversation_id": client.bootstrap_conversation(), "query": name})
    for item in _find_list(res) if not isinstance(res, list) else res:
        if isinstance(item, dict) and (item.get("datapack_name") or item.get("name")) == name:
            return str(item.get("datapack_id") or item.get("id"))
    return None


def run_round(rnd: Round, *, memory_kind: str, llm_provider: str, settings: Settings, limit: int | None,
              budget: Budget, run_id: str | None = None, save: bool = True) -> dict:
    run_id = run_id or f"s{rnd.seed}-{memory_kind}-{llm_provider}-{time.strftime('%Y%m%d-%H%M%S')}"
    memory = make_memory(memory_kind, budget, run_id, settings)
    llm = make_llm(llm_provider, budget, settings.aws_region)
    budget.price_in_per_m, budget.price_out_per_m = price_for(settings.coordinator_model)
    blue = BluePipeline(rnd.history, memory, llm, settings.channel_model, settings.coordinator_model)
    bank = Bank(rnd.labels, rnd.events)
    events = rnd.events[:limit] if limit else rnd.events
    processed: set[int] = set()
    stopped_early = None
    try:
        for e in events:
            processed.add(e.seq)
            if not bank.is_live(e) or bank.pre_declined(e):
                continue
            d = blue.handle(e)
            blue.feedback(e, d, bank.apply(e, d))
    except BudgetExceeded as exc:
        stopped_early = str(exc)
    finally:
        memory.close()

    result = {
        "run_id": run_id, "seed": rnd.seed, "memory": memory_kind, "llm": llm_provider,
        "events_processed": len(processed), "stopped_early": stopped_early,
        "metrics": score(bank, processed), "blue": blue.stats(), "budget": budget.summary(),
        "degraded": getattr(memory, "degraded", [])[:20], "llm_errors": getattr(llm, "errors", [])[:20],
    }
    if save:
        out = RUNS_DIR / run_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        with (out / "traces.jsonl").open("w", encoding="utf-8") as f:
            for tr in blue.traces:
                lab = bank.labels[tr["seq"]]
                f.write(json.dumps({**tr, "_truth": {"actor": lab.actor, "family": lab.family, "step": lab.step}}) + "\n")
        result["out_dir"] = str(out)
    return result
