"""Coordinator: per-account case assessment from shared-memory evidence, guardrails, decision and trace.

It keeps no private state about accounts: all of its evidence comes from memory (via the channel agent's
retrieval, passed along so no extra search is spent). In private-memory mode that evidence is only the
channel agent's own past signals, which is exactly the "no shared memory" baseline.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ...memory.base import MemoryBackend, SignalRecord
from ...sim.models import Decision, Event, EventType, stricter
from ..patterns import Pattern, PatternHit, find_hits
from ..rules import Tier0
from ..schemas import COORDINATOR_SCHEMA, CoordinatorOut
from .channel import evidence_block, untrusted

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
HALF_LIFE = 24 * 60
VERIFIED = "step_up_passed"
CONTAINED = "step_up_failed"   # an attacker failed an OTP on this device: incident contained
LARGE_RATIO = 5.0           # legit transfers in the sim run 2-4x the user's median
CONTACT_WINDOW = 72 * 60
PATTERN_BOOST = 0.4         # a learned-pattern match multiplies remaining "innocence" by (1 - this)
NEXT_STEP = {0: "probe", 1: "credential access", 2: "foothold (new device)", 3: "recovery abuse (reset/contact change)",
             4: "monetization test (new payee, tiny payment)", 5: "objective (large transfer / vault)", 6: "repeat cash-out"}


def drop_contained(e: Event, evidence: list[SignalRecord], known_device: bool) -> list[SignalRecord]:
    """After an attacker fails a step-up on device D, D's evidence must not keep convicting the real owner on
    their own established device. Evidence from D still counts if D comes back, or on unknown devices."""
    contained = {s.device for s in evidence if s.account == e.account and s.signal_type == CONTAINED}
    if not contained or not known_device or e.device in contained:
        return evidence
    return [s for s in evidence if not (s.account == e.account and s.device in contained)]


@dataclass
class Assessment:
    risk: float
    stage: int
    channels: list[str]
    recovery_seen: bool
    cross_account: int
    evidence_ids: list[str]
    floor: Decision
    floor_reasons: list[str] = field(default_factory=list)
    pattern: PatternHit | None = None

    def triggers(self, sig: SignalRecord, t0: Tier0) -> bool:
        return self.risk >= 0.65 or sig.severity >= 0.75 or (t0.sensitive and self.risk >= 0.45) \
            or self.floor != Decision.ALLOW


class Coordinator:
    agent_id = "coordinator"

    def __init__(self, memory: MemoryBackend, llm, model: str, effort: str = "medium",
                 patterns: list[Pattern] | None = None, playbooks: dict[str, str] | None = None,
                 playbook_lookup=None):
        self.memory, self.llm, self.model, self.effort = memory, llm, model, effort
        self.system = (PROMPTS / "coordinator.md").read_text(encoding="utf-8")
        self.invocations = 0
        self.patterns = [p for p in (patterns or []) if p.status == "promoted"]
        self.playbooks = playbooks or {}
        self.playbook_lookup = playbook_lookup  # optional callable(Pattern) -> citation (Meko hybrid KB search)
        self.pattern_hits = 0

    def assess(self, e: Event, t0: Tier0, sig: SignalRecord, evidence: list[SignalRecord],
               known_device: bool = False) -> Assessment:
        # a passed step-up (written to memory as a verification marker) clears earlier evidence on that account,
        # EXCEPT strong recovery signals: if the contact details were hijacked, the attacker passes OTPs too
        evidence = drop_contained(e, evidence, known_device)
        verified_at = max((s.t for s in evidence if s.account == e.account and s.signal_type == VERIFIED), default=None)
        seen, signals = set(), []
        for s in evidence + [sig]:
            key = (s.seq, s.agent_id, s.account)
            if key in seen or s.signal_type in (VERIFIED, CONTAINED):
                continue
            seen.add(key)
            if verified_at is not None and s.account == e.account and s.t <= verified_at \
                    and not (s.step_hint == 4 and s.severity >= 0.55):
                continue
            signals.append(s)
        keep = 1.0
        for s in signals:
            w = 0.5 ** (max(0, e.t - s.t) / HALF_LIFE)
            if s.account != e.account:
                w *= 0.5  # same device/IP seen on another account: ring evidence, weighted lower
            elif known_device and s.device != e.device:
                w *= 0.5  # evidence tied to another device implicates the owner's established device less
            keep *= 1 - min(1.0, s.severity * w)
        risk = round(1 - keep, 3)
        own = [s for s in signals if s.account == e.account]
        strong = [s for s in own if s.severity >= 0.55]
        stage = max((s.step_hint for s in strong), default=0)
        channels = sorted({s.channel for s in own if s.severity >= 0.3 and e.t - s.t <= 24 * 60
                           and s.agent_id != "ring-hunter"})
        # an EARLIER recovery/contact change: from then on an OTP may reach the attacker. The current event does
        # not count: while a contact change is pending, the OTP still goes to the owner's original number.
        # A recovery change that was itself confirmed by an OTP to the ORIGINAL number (a verification marker
        # on the same event) is the customer's own, so it does not count either.
        verified_seqs = {s.seq for s in evidence if s.account == e.account and s.signal_type == VERIFIED}
        recovery_seen = any(s.step_hint == 4 and s.seq != e.seq and s.seq not in verified_seqs for s in strong)
        cross = len({s.account for s in signals if s.account != e.account and s.severity >= 0.3})

        floor, reasons = Decision.ALLOW, []
        # recovery/contact changes on this account in the last 72h that no OTP confirmed: after one of these an
        # OTP may reach the attacker, so a step-up is no longer a safe answer for money movement
        unconfirmed_recovery = any(
            s.account == e.account and s.event_type in (EventType.CONTACT_CHANGE.value, EventType.PASSWORD_RESET.value)
            and s.seq != e.seq and s.seq not in verified_seqs and 0 <= e.t - s.t <= CONTACT_WINDOW for s in signals)
        if e.type == EventType.VAULT_ACCESS:
            floor = stricter(floor, Decision.STEP_UP); reasons.append("vault access always needs step-up")
            if sig.severity >= 0.5 and (recovery_seen or unconfirmed_recovery):
                floor = Decision.BLOCK
                reasons.append("risky vault access after an unconfirmed recovery change: an OTP may reach the attacker")
        if len(channels) >= 3:
            floor = stricter(floor, Decision.STEP_UP); reasons.append(f"{len(channels)} channels flagged within 24h")
        if "instruction_like_text_in_ticket" in sig.rationale or "instruction" in sig.signal_type:
            floor = stricter(floor, Decision.STEP_UP); reasons.append("instruction-like text in customer channel")
        if recovery_seen and e.type in (EventType.TRANSFER, EventType.VAULT_ACCESS, EventType.NEW_PAYEE) and risk >= 0.5:
            floor = Decision.BLOCK; reasons.append("money movement after suspicious recovery: step-up would reach attacker")
        if e.type in (EventType.TRANSFER, EventType.VAULT_ACCESS) and t0.amount_ratio >= LARGE_RATIO:
            floor = stricter(floor, Decision.STEP_UP)
            reasons.append(f"amount {t0.amount_ratio:.0f}x this user's usual needs step-up")
            if any(s.account == e.account and s.event_type == EventType.CONTACT_CHANGE.value
                   and 0 <= e.t - s.t <= CONTACT_WINDOW for s in signals):
                floor = Decision.BLOCK
                reasons.append("large transfer within 72h of a contact change: an OTP would reach the new number")
        hit = None
        if self.patterns:
            hits = find_hits(self.patterns, signals, e.account)
            if hits:
                hit = hits[0]
                self.pattern_hits += 1
                risk = round(1 - (1 - risk) * (1 - PATTERN_BOOST), 3)
                if hit.pattern.next_step >= 3:
                    floor = stricter(floor, Decision.STEP_UP)
                    reasons.append(f"matches learned attack pattern {hit.pattern.id}: next expected "
                                   f"{hit.pattern.next} (step {hit.pattern.next_step}); act before it")
        return Assessment(risk, stage, channels, recovery_seen, cross,
                          [s.id for s in signals if s.id], floor, reasons, hit)

    def rule_decision(self, a: Assessment) -> CoordinatorOut:
        money = self._money_event
        # Block only when a step-up would not work (recovery abused) or money is about to move on a very risky
        # account; otherwise a step-up stops an attacker just as well and costs a real customer far less.
        if (a.recovery_seen and a.risk >= 0.65) or (a.risk >= 0.85 and (money or a.stage >= 4)):
            d = "block"
        elif a.risk >= 0.65:
            d = "step_up"
        else:
            d = "allow"
        why = (f"risk={a.risk} stage={a.stage} channels={a.channels} recovery_seen={a.recovery_seen} "
               f"cross_account={a.cross_account}")
        if a.recovery_seen and d == "block":
            why += "; contact details may be attacker-controlled so step-up is unsafe"
        nxt = NEXT_STEP[a.stage]
        if a.pattern:
            why += f"; {a.pattern.describe()}"
            nxt = f"{a.pattern.pattern.next} (learned pattern {a.pattern.pattern.id})"
        if a.floor_reasons:
            why += f"; guardrails: {'; '.join(a.floor_reasons)}"
        return CoordinatorOut(decision=d, stage_estimate=a.stage, predicted_next_step=nxt[:120],
                              evidence_ids=a.evidence_ids[-10:], rationale=why[:800])

    _money_event = False

    def block_justified(self, a: Assessment) -> bool:
        return a.floor == Decision.BLOCK or (a.recovery_seen and a.risk >= 0.65) or \
            (self._money_event and a.risk >= 0.85)

    def decide(self, e: Event, t0: Tier0, sig: SignalRecord, evidence: list[SignalRecord], a: Assessment):
        self.invocations += 1
        self._money_event = e.type in (EventType.TRANSFER, EventType.VAULT_ACCESS, EventType.PAYMENT, EventType.NEW_PAYEE)
        out, result, source = self.rule_decision(a), None, "rules"
        if not self.llm.is_fake:
            user = (f"CURRENT EVENT: {e.describe()}{untrusted(e.text)}\n"
                    f"NEW SIGNAL id={sig.id}: {sig.to_text()}\n"
                    f"COMPUTED: risk={a.risk} stage={a.stage} channels_24h={a.channels} "
                    f"suspicious_recovery_seen={a.recovery_seen} other_accounts_sharing_device_or_ip={a.cross_account}\n"
                    f"GUARDRAIL FLOOR (you cannot go below): {a.floor.value} {a.floor_reasons}\n"
                    + (f"KNOWN ATTACK PATTERN (learned from past confirmed cases): {a.pattern.describe()}\n"
                       if a.pattern else "") +
                    f"EVIDENCE FROM SHARED MEMORY:\n{evidence_block(evidence)}")
            result = self.llm.structured(model=self.model, system=self.system, user=user, schema=COORDINATOR_SCHEMA,
                                         out_model=CoordinatorOut, effort=self.effort, max_tokens=4096)
            if result is not None:
                out, source = result.data, "llm"  # type: ignore[assignment]
        decision = stricter(Decision(out.decision), a.floor)
        ceiling = None
        if decision == Decision.BLOCK and not self.block_justified(a):
            # Ceiling the model cannot exceed: locking a customer needs hard evidence. Without it a step-up stops an
            # attacker just as well (the OTP goes to the real owner) and costs a real customer one OTP.
            decision, ceiling = Decision.STEP_UP, ("block needs a suspicious recovery change, a block guardrail, or "
                                                   "risky money movement; capped at step-up")
        trace = {
            "seq": e.seq, "t": e.t, "account": e.account, "event": e.describe(), "decision": decision.value,
            "llm_decision": out.decision, "source": source, "floor": a.floor.value, "floor_reasons": a.floor_reasons,
            "ceiling": ceiling, "recovery_seen": a.recovery_seen,
            "risk": a.risk, "stage": out.stage_estimate, "predicted_next": out.predicted_next_step,
            "channels": a.channels, "signal": sig.to_text(), "signal_id": sig.id,
            "evidence": [s.to_text() for s in evidence[-10:]], "evidence_ids": out.evidence_ids,
            "rationale": out.rationale,
            "pattern": a.pattern.describe() if a.pattern else None,
            "pattern_evidence_ids": a.pattern.evidence_ids if a.pattern else [],
            "playbook": self._playbook(a.pattern.pattern) if a.pattern else None,
        }
        trace["_tokens"] = (result.model, result.input_tokens, result.output_tokens) if result is not None else None
        return decision, trace

    def _playbook(self, p: Pattern) -> str | None:
        if self.playbook_lookup is not None:
            cite = self.playbook_lookup(p)
            if cite:
                return cite
        return self.playbooks.get(p.id)

    def write_trace(self, e: Event, t0: Tier0, trace: dict) -> None:
        """Write the final decision (after the verifier) to the account's Meko case conversation."""
        v = trace.get("verifier")
        reasoning = trace["rationale"]
        if v and v["final"] != v["proposed"]:
            reasoning += f" Verifier softened {v['proposed']} to {v['final']}: {v['innocent_explanation']}"
        self.memory.append_case(
            e.account, self.agent_id, summary=f"{e.describe()} | tier0={t0.features}",
            decision_json=json.dumps({k: trace.get(k) for k in ("decision", "risk", "stage", "predicted_next",
                                                                "evidence_ids", "pattern")}),
            reasoning=reasoning[:1500],
            plan=f"stage {trace['stage']}; expected next: {trace['predicted_next']}; action: {trace['decision']}",
        )
        tok = trace.pop("_tokens", None)
        if tok:
            self.memory.record_tokens(e.account, *tok)
