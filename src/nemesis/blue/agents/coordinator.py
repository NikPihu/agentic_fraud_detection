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
from ..rules import Tier0
from ..schemas import COORDINATOR_SCHEMA, CoordinatorOut
from .channel import evidence_block, untrusted

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
HALF_LIFE = 24 * 60
VERIFIED = "step_up_passed"
NEXT_STEP = {0: "probe", 1: "credential access", 2: "foothold (new device)", 3: "recovery abuse (reset/contact change)",
             4: "monetization test (new payee, tiny payment)", 5: "objective (large transfer / vault)", 6: "repeat cash-out"}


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

    def triggers(self, sig: SignalRecord, t0: Tier0) -> bool:
        return self.risk >= 0.65 or sig.severity >= 0.75 or (t0.sensitive and self.risk >= 0.45) \
            or self.floor != Decision.ALLOW


class Coordinator:
    agent_id = "coordinator"

    def __init__(self, memory: MemoryBackend, llm, model: str, effort: str = "medium"):
        self.memory, self.llm, self.model, self.effort = memory, llm, model, effort
        self.system = (PROMPTS / "coordinator.md").read_text(encoding="utf-8")
        self.invocations = 0

    def assess(self, e: Event, t0: Tier0, sig: SignalRecord, evidence: list[SignalRecord],
               known_device: bool = False) -> Assessment:
        # a passed step-up (written to memory as a verification marker) clears earlier evidence on that account,
        # EXCEPT strong recovery signals: if the contact details were hijacked, the attacker passes OTPs too
        verified_at = max((s.t for s in evidence if s.account == e.account and s.signal_type == VERIFIED), default=None)
        seen, signals = set(), []
        for s in evidence + [sig]:
            key = (s.seq, s.agent_id, s.account)
            if key in seen or s.signal_type == VERIFIED:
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
        channels = sorted({s.channel for s in own if s.severity >= 0.3 and e.t - s.t <= 24 * 60})
        recovery_seen = any(s.step_hint == 4 for s in strong)
        cross = len({s.account for s in signals if s.account != e.account and s.severity >= 0.3})

        floor, reasons = Decision.ALLOW, []
        if e.type == EventType.VAULT_ACCESS:
            floor = stricter(floor, Decision.STEP_UP); reasons.append("vault access always needs step-up")
            if sig.severity >= 0.5:
                floor = Decision.BLOCK; reasons.append("vault access with a risky signal")
        if len(channels) >= 3:
            floor = stricter(floor, Decision.STEP_UP); reasons.append(f"{len(channels)} channels flagged within 24h")
        if "instruction_like_text_in_ticket" in sig.rationale or "instruction" in sig.signal_type:
            floor = stricter(floor, Decision.STEP_UP); reasons.append("instruction-like text in customer channel")
        if recovery_seen and e.type in (EventType.TRANSFER, EventType.VAULT_ACCESS, EventType.NEW_PAYEE) and risk >= 0.5:
            floor = Decision.BLOCK; reasons.append("money movement after suspicious recovery: step-up would reach attacker")
        return Assessment(risk, stage, channels, recovery_seen, cross,
                          [s.id for s in signals if s.id], floor, reasons)

    def rule_decision(self, a: Assessment) -> CoordinatorOut:
        if a.risk >= 0.85 or (a.recovery_seen and a.risk >= 0.65):
            d = "block"
        elif a.risk >= 0.65:
            d = "step_up"
        else:
            d = "allow"
        why = (f"risk={a.risk} stage={a.stage} channels={a.channels} recovery_seen={a.recovery_seen} "
               f"cross_account={a.cross_account}")
        if a.recovery_seen and d == "block":
            why += "; contact details may be attacker-controlled so step-up is unsafe"
        return CoordinatorOut(decision=d, stage_estimate=a.stage, predicted_next_step=NEXT_STEP[a.stage],
                              evidence_ids=a.evidence_ids[-10:], rationale=why)

    def decide(self, e: Event, t0: Tier0, sig: SignalRecord, evidence: list[SignalRecord], a: Assessment):
        self.invocations += 1
        out, result, source = self.rule_decision(a), None, "rules"
        if not self.llm.is_fake:
            user = (f"CURRENT EVENT: {e.describe()}{untrusted(e.text)}\n"
                    f"NEW SIGNAL id={sig.id}: {sig.to_text()}\n"
                    f"COMPUTED: risk={a.risk} stage={a.stage} channels_24h={a.channels} "
                    f"suspicious_recovery_seen={a.recovery_seen} other_accounts_sharing_device_or_ip={a.cross_account}\n"
                    f"GUARDRAIL FLOOR (you cannot go below): {a.floor.value} {a.floor_reasons}\n"
                    f"EVIDENCE FROM SHARED MEMORY:\n{evidence_block(evidence)}")
            result = self.llm.structured(model=self.model, system=self.system, user=user, schema=COORDINATOR_SCHEMA,
                                         out_model=CoordinatorOut, effort=self.effort, max_tokens=4096)
            if result is not None:
                out, source = result.data, "llm"  # type: ignore[assignment]
        decision = stricter(Decision(out.decision), a.floor)
        trace = {
            "seq": e.seq, "t": e.t, "account": e.account, "event": e.describe(), "decision": decision.value,
            "llm_decision": out.decision, "source": source, "floor": a.floor.value, "floor_reasons": a.floor_reasons,
            "risk": a.risk, "stage": out.stage_estimate, "predicted_next": out.predicted_next_step,
            "channels": a.channels, "signal": sig.to_text(), "signal_id": sig.id,
            "evidence": [s.to_text() for s in evidence[-10:]], "evidence_ids": out.evidence_ids,
            "rationale": out.rationale,
        }
        self.memory.append_case(
            e.account, self.agent_id, summary=f"{e.describe()} | tier0={t0.features}",
            decision_json=json.dumps({k: trace[k] for k in ("decision", "risk", "stage", "predicted_next", "evidence_ids")}),
            reasoning=out.rationale,
            plan=f"stage {out.stage_estimate}; expected next: {out.predicted_next_step}; action: {decision.value}",
        )
        if result is not None:
            self.memory.record_tokens(e.account, result.model, result.input_tokens, result.output_tokens)
        return decision, trace
