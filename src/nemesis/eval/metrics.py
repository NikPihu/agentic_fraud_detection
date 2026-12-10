"""Scoring. The only blue-facing code allowed to read sealed labels (through the Bank)."""
from __future__ import annotations

from collections import defaultdict

from ..sim.bank import Bank
from ..sim.models import FINAL_STEP


def score(bank: Bank, processed_seqs: set[int]) -> dict:
    seen_attacks = {bank.labels[s].attack_id for s in processed_seqs if bank.labels[s].actor == "attacker"}
    rows = [bank.attacks[a] for a in sorted(seen_attacks)]

    def summarize(sts) -> dict:
        n = len(sts)
        caught = [s for s in sts if s.stopped_at is not None and not s.completed]
        taken = [s for s in sts if s.completed]
        early = [int(FINAL_STEP) - s.stopped_at for s in caught]
        return {
            "attacks": n,
            "caught_before_takeover": len(caught),
            "takeovers": len(taken),
            "unfinished_in_window": n - len(caught) - len(taken),
            "catch_rate": round(len(caught) / n, 3) if n else None,
            "mean_steps_early": round(sum(early) / len(early), 2) if early else None,
            "stopped_at_steps": sorted(s.stopped_at for s in caught),
        }

    by_family = defaultdict(list)
    for s in rows:
        by_family[s.family].append(s)
    st = bank.stats
    return {
        "overall": summarize(rows),
        "seen_variants": summarize([s for s in rows if not s.holdout]),
        "holdout_variants": summarize([s for s in rows if s.holdout]),
        "by_family": {f: summarize(v) for f, v in sorted(by_family.items())},
        "legit": {
            "events": st.legit_events,
            "false_step_ups": st.legit_step_ups,
            "false_blocks": st.legit_blocks,
            "declined_while_locked": st.legit_declined,
            "accounts_wrongly_locked": len(st.legit_accounts_locked),
            "step_up_rate": round(st.legit_step_ups / st.legit_events, 4) if st.legit_events else None,
        },
        "vault_breached": st.vault_breached,
    }
