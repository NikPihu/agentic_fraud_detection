"""python -m nemesis generate | run | learn | eval | report | arena | coevolve | meko-check"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .budget import Budget
from .config import DATAPACKS, ROOT, Settings


def _print(obj) -> None:
    print(json.dumps(obj, indent=2))


def cmd_generate(args) -> None:
    from .sim.stream import build_round, save_round
    rnd = build_round(args.seed, suite=args.suite)
    path = save_round(rnd, suite=args.suite)
    attackers = sum(1 for l in rnd.labels.values() if l.actor == "attacker")
    print(f"round {args.seed} ({args.suite}): {len(rnd.events)} events ({attackers} attacker), "
          f"{len(rnd.history)} history -> {path}")


def _meko_pack(client, key: str) -> str:
    from .memory.meko import MekoError
    from .runner import find_datapack
    pid = find_datapack(client, DATAPACKS[key])
    if not pid:
        raise MekoError(f"datapack '{DATAPACKS[key]}' not found; create it first (Nemesis asks before creating)")
    return pid


def build_config(args, budget: Budget, s: Settings):
    """BlueConfig from CLI flags. Returns (config, meko_client_or_None)."""
    from .blue.pipeline import BlueConfig
    from .learn.store import PatternStore
    cfg = BlueConfig(policy=args.policy, verifier=not args.no_verifier, ring_hunter=not args.no_ring)
    client = None
    if args.patterns == "local":
        store = PatternStore()
        cfg.patterns, cfg.playbooks = store.promoted(), store.playbook_citations()
    elif args.patterns == "meko":
        from .learn.meko_sync import PlaybookLookup, pull_patterns
        from .memory.meko import MekoClient
        client = MekoClient(s.meko_url, s.meko_api_key)
        budget.charge_meko("memory_get_all")
        cfg.patterns = pull_patterns(client, _meko_pack(client, "patterns"))
        cfg.playbook_lookup = PlaybookLookup(client, _meko_pack(client, "playbooks"), budget)
        print(f"loaded {len(cfg.patterns)} promoted patterns from Meko", file=sys.stderr)
    return cfg, client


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
        if args.patterns == "meko":
            args.patterns = "local"
    cfg, client = build_config(args, budget, s)
    try:
        res = run_round(load_round(args.seed, suite=args.suite), memory_kind=memory, llm_provider=llm, settings=s,
                        limit=args.limit, budget=budget, save=not args.dry_run, fake_damp=args.fake_damp, config=cfg,
                        run_id=args.run_id)
    finally:
        if client:
            client.close()
    if args.dry_run:
        b = res["budget"]
        print(f"DRY RUN estimate for --limit {args.limit or 'all'}: "
              f"~{res['blue']['est_llm_calls_if_real']} LLM calls, {b['memory_calls_total']} memory calls "
              f"{b['memory_calls_by_tool']}")
        from .blue.llm import price_for
        pin, pout = price_for(s.coordinator_model)
        print(f"rough cost at {s.coordinator_model} list price (~1.8K in / 0.4K out per call): "
              f"${res['blue']['est_llm_calls_if_real'] * (1800 * pin + 400 * pout) / 1e6:.3f}")
    _print({k: res.get(k) for k in ("run_id", "config", "events_processed", "stopped_early", "metrics", "blue",
                                    "budget", "out_dir")})
    if res.get("degraded"):
        print(f"degraded memory calls: {len(res['degraded'])}", file=sys.stderr)
    if res.get("out_dir") and not args.no_report:
        from .eval.dashboard import write_dashboard
        print(f"dashboard: {write_dashboard(Path(res['out_dir']))}", file=sys.stderr)


def cmd_learn(args) -> None:
    from .learn.loop import learn
    from .learn.store import PatternStore
    from .runner import RUNS_DIR
    runs = [Path(r) if Path(r).exists() else RUNS_DIR / r for r in args.runs]
    for r in runs:
        if not (r / "decisions.jsonl").exists():
            sys.exit(f"{r} has no decisions.jsonl (run it with the current version first)")
    replay = [(int(x.split(":")[0]), x.split(":")[1] if ":" in x else "standard") for x in args.replay]
    store = PatternStore(Path(args.store)) if args.store else PatternStore()
    res = learn(runs, store, replay, damp=args.damp)
    _print({k: v for k, v in res.items() if k != "regression"} | {"regression_ok": res["regression"]["ok"],
                                                                   "regression_reasons": res["regression"]["reasons"]})
    if args.push_meko and res["promoted"]:
        from .learn.meko_sync import push_patterns, upload_playbooks
        from .memory.meko import MekoClient
        s = Settings()
        client = MekoClient(s.meko_url, s.meko_api_key)
        try:
            fresh = [store.patterns[i] for i in res["promoted"]]
            print("meko patterns:", push_patterns(client, _meko_pack(client, "patterns"), fresh))
            print("meko playbooks:", upload_playbooks(client, _meko_pack(client, "playbooks"),
                                                       [Path(p) for p in res["playbooks"]]))
        finally:
            client.close()


def cmd_eval(args) -> None:
    from .eval.harness import evaluate, save, to_markdown
    from .learn.store import PatternStore
    store = PatternStore(Path(args.store)) if args.store else PatternStore()
    pats = store.promoted() if args.with_patterns else []
    res = evaluate(args.seeds, args.suites, args.damp, pats)
    md = to_markdown(res, f"Offline evaluation (damp {args.damp})")
    d = save(res, md)
    print(md)
    print(f"\nsaved: {d}", file=sys.stderr)
    if args.publish:
        out = ROOT / "docs" / args.publish
        out.write_text(md, encoding="utf-8")
        print(f"published: {out}", file=sys.stderr)


def cmd_report(args) -> None:
    from .eval.dashboard import write_dashboard
    from .runner import RUNS_DIR
    d = Path(args.run) if Path(args.run).exists() else RUNS_DIR / args.run
    print(write_dashboard(d))


def cmd_arena(args) -> None:
    from .arena.online import run_arena
    s = Settings()
    budget = Budget(max_llm_calls=args.max_llm_calls or s.max_llm_calls,
                    max_meko_calls=args.max_meko_calls or s.max_meko_calls)
    res = run_arena(seed=args.seed, red=args.red, memory_kind=args.memory, llm_provider=args.llm, settings=s,
                    budget=budget, fake_damp=args.fake_damp, n_attackers=args.attackers, action_budget=args.actions,
                    red_memory=Path(args.red_memory) if args.red_memory else None)
    if args.brief:
        res = {k: v for k, v in res.items() if k not in ("attackers", "red_team_memory", "metrics")} | {
            "legit_customers": res["metrics"]["legit"],
            "attackers": {a: {k: p[k] for k in ("reached", "challenges", "locked", "breach", "tactic")}
                          for a, p in res["attackers"].items()}}
    _print(res)


def cmd_coevolve(args) -> None:
    from .arena.coevolve import coevolve
    s = Settings()
    res = coevolve(tag=args.tag, red=args.red, rounds=args.rounds, base_seed=args.seed, memory_kind=args.memory,
                   llm_provider=args.llm, fake_damp=args.fake_damp, n_attackers=args.attackers,
                   action_budget=args.actions, blue_learns=not args.frozen_blue,
                   start_from_vetted=not args.empty_blue, settings=s,
                   budget_factory=lambda: Budget(max_llm_calls=args.max_llm_calls or s.max_llm_calls,
                                                 max_meko_calls=args.max_meko_calls or s.max_meko_calls))
    from .arena.coevolve import to_markdown
    print(to_markdown(res))
    print(f"saved: {res['dir']}", file=sys.stderr)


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


def _blue_flags(r) -> None:
    r.add_argument("--policy", default="agents", choices=["agents", "rules-only"])
    r.add_argument("--no-verifier", action="store_true")
    r.add_argument("--no-ring", action="store_true")
    r.add_argument("--patterns", default="none", choices=["none", "local", "meko"],
                   help="learned attack patterns: none, the local store, or Meko (rta-patterns + rta-playbooks)")


def main(argv=None) -> None:
    from .sim.stream import SUITES
    p = argparse.ArgumentParser(prog="nemesis")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--suite", default="standard", choices=SUITES)
    g.set_defaults(fn=cmd_generate)

    r = sub.add_parser("run", help="one round through blue; writes summary, traces, decisions, dashboard")
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--suite", default="standard", choices=SUITES)
    r.add_argument("--memory", default="local", choices=["local", "local-private", "meko", "meko-private"])
    r.add_argument("--llm", default="fake", choices=["fake", "converse", "bedrock", "anthropic"],
                   help="fake = offline rules (free). Paid providers need an explicit flag.")
    r.add_argument("--limit", type=int, default=None)
    r.add_argument("--max-llm-calls", type=int, default=None)
    r.add_argument("--max-meko-calls", type=int, default=None)
    r.add_argument("--dry-run", action="store_true", help="FakeLLM + local memory; prints call estimates")
    r.add_argument("--fake-damp", type=float, default=0.0,
                   help="offline only: simulate a lenient LLM (1.0 = worst case the guardrails allow)")
    r.add_argument("--run-id", default=None)
    r.add_argument("--no-report", action="store_true", help="skip writing the HTML dashboard")
    _blue_flags(r)
    r.set_defaults(fn=cmd_run)

    lr = sub.add_parser("learn", help="postmortem -> gate -> promote -> regression replay over finished runs")
    lr.add_argument("--runs", nargs="+", required=True, help="run ids or run directories")
    lr.add_argument("--replay", nargs="*", default=["7:standard", "7:stealth"], help="seed:suite rounds to replay")
    lr.add_argument("--damp", type=float, default=1.0)
    lr.add_argument("--store", default=None, help="pattern store path (default data/patterns/store.json)")
    lr.add_argument("--push-meko", action="store_true", help="also add + promote patterns and upload playbooks to Meko")
    lr.set_defaults(fn=cmd_learn)

    ev = sub.add_parser("eval", help="all baselines/ablations over several seeds and suites (offline)")
    ev.add_argument("--seeds", type=int, nargs="+", default=[7, 11, 23, 42])
    ev.add_argument("--suites", nargs="+", default=list(SUITES), choices=SUITES)
    ev.add_argument("--damp", type=float, default=1.0)
    ev.add_argument("--with-patterns", action="store_true")
    ev.add_argument("--store", default=None)
    ev.add_argument("--publish", default=None, help="also write the markdown to docs/<name>")
    ev.set_defaults(fn=cmd_eval)

    rp = sub.add_parser("report", help="write the HTML dashboard for a finished run")
    rp.add_argument("run")
    rp.set_defaults(fn=cmd_report)

    ar = sub.add_parser("arena", help="online arena: an adaptive red agent acts against live blue decisions")
    ar.add_argument("--seed", type=int, default=7)
    ar.add_argument("--red", default="adaptive", help="scripted | adaptive | module.path:ClassName")
    ar.add_argument("--attackers", type=int, default=6)
    ar.add_argument("--actions", type=int, default=40, help="action budget per attacker")
    ar.add_argument("--memory", default="local", choices=["local", "local-private", "meko", "meko-private"])
    ar.add_argument("--llm", default="fake", choices=["fake", "converse", "bedrock", "anthropic"])
    ar.add_argument("--fake-damp", type=float, default=0.0)
    ar.add_argument("--max-llm-calls", type=int, default=None)
    ar.add_argument("--max-meko-calls", type=int, default=None)
    ar.add_argument("--red-memory", default=None, help="JSON file: red's team memory, loaded before and saved after")
    ar.add_argument("--brief", action="store_true", help="print a short summary instead of full histories")
    ar.set_defaults(fn=cmd_arena)

    co = sub.add_parser("coevolve", help="rounds of arena fights; red keeps its memory, blue learns after each")
    co.add_argument("--tag", required=True, help="experiment name; state goes to data/coevolve/<tag>/")
    co.add_argument("--red", default="adaptive")
    co.add_argument("--rounds", type=int, default=5)
    co.add_argument("--seed", type=int, default=101, help="first seed; round i uses seed+i")
    co.add_argument("--attackers", type=int, default=6)
    co.add_argument("--actions", type=int, default=40)
    co.add_argument("--memory", default="local", choices=["local", "local-private", "meko", "meko-private"])
    co.add_argument("--llm", default="fake", choices=["fake", "converse", "bedrock", "anthropic"])
    co.add_argument("--fake-damp", type=float, default=1.0)
    co.add_argument("--frozen-blue", action="store_true", help="blue does not learn between rounds (control)")
    co.add_argument("--empty-blue", action="store_true", help="start without the vetted patterns")
    co.add_argument("--max-llm-calls", type=int, default=None)
    co.add_argument("--max-meko-calls", type=int, default=None)
    co.set_defaults(fn=cmd_coevolve)

    m = sub.add_parser("meko-check"); m.set_defaults(fn=cmd_meko_check)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
