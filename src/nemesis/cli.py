"""python -m nemesis generate | run | meko-check"""
from __future__ import annotations

import argparse
import json
import sys

from .budget import Budget
from .config import DATAPACKS, Settings


def _print(obj) -> None:
    print(json.dumps(obj, indent=2))


def cmd_generate(args) -> None:
    from .sim.stream import build_round, save_round
    rnd = build_round(args.seed)
    path = save_round(rnd)
    attackers = sum(1 for l in rnd.labels.values() if l.actor == "attacker")
    print(f"round {args.seed}: {len(rnd.events)} events ({attackers} attacker), {len(rnd.history)} history -> {path}")


def cmd_run(args) -> None:
    from .runner import run_round
    from .sim.stream import load_round
    s = Settings()
    memory, llm = args.memory, args.llm
    if args.dry_run:
        memory = "local-private" if memory.endswith("-private") else "local"
        llm = "fake"
    budget = Budget(max_llm_calls=args.max_llm_calls or s.max_llm_calls,
                    max_meko_calls=args.max_meko_calls or s.max_meko_calls)
    if args.dry_run:
        budget.max_llm_calls = budget.max_meko_calls = 10**9
    res = run_round(load_round(args.seed), memory_kind=memory, llm_provider=llm, settings=s,
                    limit=args.limit, budget=budget, save=not args.dry_run)
    if args.dry_run:
        b = res["budget"]
        print(f"DRY RUN estimate for --limit {args.limit or 'all'}: "
              f"~{res['blue']['est_llm_calls_if_real']} LLM calls, {b['memory_calls_total']} memory calls "
              f"{b['memory_calls_by_tool']}")
        from .blue.llm import price_for
        pin, pout = price_for(s.coordinator_model)
        print(f"rough cost at {s.coordinator_model} list price (~1.8K in / 0.4K out per call): "
              f"${res['blue']['est_llm_calls_if_real'] * (1800 * pin + 400 * pout) / 1e6:.3f}")
    _print({k: res[k] for k in ("run_id", "events_processed", "stopped_early", "metrics", "blue", "budget")})
    if res.get("degraded"):
        print(f"degraded memory calls: {len(res['degraded'])}", file=sys.stderr)


def cmd_meko_check(args) -> None:
    from .memory.meko import MekoClient, _find_list
    s = Settings()
    print("secrets present:", s.presence())
    if not s.meko_api_key:
        sys.exit("MEKO_API_KEY missing: copy .env.example to .env and fill it in (never paste keys in chat)")
    client = MekoClient(s.meko_url, s.meko_api_key)
    try:
        tools = client.list_tools()
        print(f"connected: {len(tools)} tools")
        conv = client.bootstrap_conversation()  # Meko requires a conversation_id even for listing
        res = client.call("datapack_list", {"conversation_id": conv, "query": "rta-"})  # read-only
        packs = res if isinstance(res, list) else _find_list(res)
        names = [p.get("datapack_name") or p.get("name") for p in packs if isinstance(p, dict)]
        print("datapacks:", names if packs else res)
        missing = [n for n in DATAPACKS.values() if n not in names]
        print("missing rta datapacks:", missing or "none")
    finally:
        client.close()


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="nemesis")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate"); g.add_argument("--seed", type=int, default=7); g.set_defaults(fn=cmd_generate)
    r = sub.add_parser("run")
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--memory", default="local", choices=["local", "local-private", "meko", "meko-private"])
    r.add_argument("--llm", default=Settings().llm_provider, choices=["fake", "converse", "bedrock", "anthropic"])
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--max-llm-calls", type=int, default=None)
    r.add_argument("--max-meko-calls", type=int, default=None)
    r.add_argument("--dry-run", action="store_true", help="FakeLLM + local memory; prints call estimates")
    r.set_defaults(fn=cmd_run)
    m = sub.add_parser("meko-check"); m.set_defaults(fn=cmd_meko_check)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
