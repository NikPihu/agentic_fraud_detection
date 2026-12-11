"""Postmortem + gate: turn confirmed attacks from a finished run into vetted, reusable attack patterns.

Inputs are the run's own files: decisions.jsonl (one explanation per event, with behaviour tags) and the
confirmed-case outcomes. In a real bank the confirmation comes from fraud reports and chargebacks after the fact;
here it comes from the sealed labels, read only after the run is over.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from ..blue.patterns import MIN_PREFIX, Pattern, Token, match_sequence

# Tags that vary between variants of the same attack (travel-like noise); dropped so patterns generalise.
VOLATILE_TAGS = {"off_hours", "unusual_city", "elevated_amount"}
MAX_PREFIX = 3
MAX_LEGIT_MATCHES = 1   # a pattern may fire on at most this many legit accounts in its source round


def _token(row: dict) -> str:
    return str(Token(row["event"], frozenset(t for t in row.get("tags", []) if t not in VOLATILE_TAGS)))


def _load(run_dir: Path) -> list[dict]:
    return [json.loads(l) for l in (run_dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


def extract(run_dir: Path) -> list[Pattern]:
    """Every window of 2-3 consecutive escalated events in a confirmed attack, plus what came next."""
    rows = _load(run_dir)
    by_attack: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["_truth"]["actor"] == "attacker" and r.get("escalated"):
            by_attack[r["_truth"]["attack_id"]].append(r)
    found: dict[tuple, Pattern] = {}
    for aid, seq in by_attack.items():
        seq.sort(key=lambda r: (r["t"], r["seq"]))
        toks = [_token(r) for r in seq]
        fam = seq[0]["_truth"]["family"] or ""
        seen_here = set()
        for k in range(MIN_PREFIX, MAX_PREFIX + 1):
            for i in range(0, len(toks) - k):
                prefix, nxt = tuple(toks[i:i + k]), toks[i + k]
                if len(set(prefix)) < 2:   # e.g. login, login: not specific enough
                    continue
                key = (prefix, nxt)
                if key in seen_here:
                    continue
                seen_here.add(key)
                if key in found:
                    p = found[key]
                    p.support += 1
                    if fam and fam not in p.families:
                        p.families.append(fam)
                else:
                    found[key] = Pattern(list(prefix), nxt, family_hint=fam, source_run=run_dir.name, families=[fam])
    return list(found.values())


def legit_sequences(run_dir: Path) -> dict[str, list[tuple[int, str, frozenset[str], None]]]:
    seqs: dict[str, list] = defaultdict(list)
    for r in _load(run_dir):
        if r["_truth"]["actor"] == "user" and r.get("escalated"):
            tags = frozenset(r.get("tags", []))
            seqs[r["account"]].append((r["t"], r["event"], tags, None))
    for s in seqs.values():
        s.sort(key=lambda x: x[0])
    return seqs


def legit_hits(p: Pattern, seqs: dict[str, list]) -> int:
    """Accounts where the runtime matcher would have fired this pattern on a legit customer."""
    toks = p.tokens()
    n = 0
    for seq in seqs.values():
        if any(match_sequence(toks, seq[:i + 1])[0] >= MIN_PREFIX for i in range(len(seq))):
            n += 1
    return n


def gate(candidates: list[Pattern], run_dirs: list[Path]) -> list[Pattern]:
    """Promote only patterns that are actionable (next step is foothold or later) and rarely match legit users."""
    seqs: dict[str, list] = {}
    for d in run_dirs:
        for acct, s in legit_sequences(d).items():
            seqs[f"{d.name}:{acct}"] = s
    for p in candidates:
        p.legit_matches = legit_hits(p, seqs)
        p.status = "promoted" if (p.next_step >= 3 and p.legit_matches <= MAX_LEGIT_MATCHES) else "rejected"
    return candidates


def playbook_markdown(patterns: list[Pattern]) -> dict[str, str]:
    """One playbook document per attack family, for the knowledge base (hybrid search target)."""
    by_fam: dict[str, list[Pattern]] = defaultdict(list)
    for p in patterns:
        if p.status == "promoted":
            by_fam[p.family_hint or "unlabelled"].append(p)
    docs = {}
    for fam, ps in sorted(by_fam.items()):
        lines = [f"# Playbook: {fam.replace('_', ' ')}", "",
                 f"Learned from confirmed account-takeover cases ({len(ps)} vetted patterns).", "",
                 "## Recognise it", ""]
        for p in sorted(ps, key=lambda p: -p.support)[:12]:
            lines.append(f"- `{p.id}`: {' → '.join(p.prefix)}, then **{p.next}** "
                         f"(seen in {p.support} attack(s), matched {p.legit_matches} legit account(s))")
        lines += ["", "## Respond", "",
                  "- Step up (OTP to the registered number) as soon as the prefix appears, before the next step.",
                  "- If the next expected step is a recovery or contact change and it has already happened from an "
                  "unknown device, block instead: an OTP would reach the attacker.",
                  "- Link any other account that shares the device or network and watch it.", ""]
        docs[fam] = "\n".join(lines)
    return docs
