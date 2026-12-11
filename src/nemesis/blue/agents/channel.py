"""Channel agents: login, device, txn, support. One class, configured per channel.

Each escalated event costs exactly one memory search (account OR device OR IP, one query) and one memory write.
"""
from __future__ import annotations

from pathlib import Path

from ...memory.base import MemoryBackend, SignalRecord
from ...sim.models import Channel, Event
from ..llm import LLMResult
from ..rules import Tier0, tags_from_features
from ..schemas import SIGNAL_SCHEMA, SignalOut

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
AGENT_IDS = {c: f"{c.value}-agent" for c in Channel}
LOOKBACK = 72 * 60  # minutes of memory considered


def untrusted(text: str | None) -> str:
    if not text:
        return ""
    clean = "".join(ch for ch in text if ch.isprintable())[:500].replace("<", "(").replace(">", ")")
    return f"\n<untrusted_customer_text>{clean}</untrusted_customer_text>"


def evidence_block(evidence: list[SignalRecord]) -> str:
    if not evidence:
        return "(no related signals in memory)"
    return "\n".join(f"- id={s.id} {s.to_text()}" for s in evidence[-15:])


class ChannelAgent:
    def __init__(self, channel: Channel, memory: MemoryBackend, llm, model: str, effort: str = "low"):
        self.channel = channel
        self.agent_id = AGENT_IDS[channel]
        self.memory, self.llm, self.model, self.effort = memory, llm, model, effort
        self.system = (PROMPTS / "channel.md").read_text(encoding="utf-8").replace("{channel}", channel.value)
        self.invocations = 0

    def heuristic(self, e: Event, t0: Tier0, evidence: list[SignalRecord]) -> SignalOut:
        """Deterministic judgement; also the fallback when the LLM fails."""
        other_channels = {s.channel for s in evidence
                          if s.account == e.account and s.channel != self.channel.value and s.severity >= 0.3}
        other_accounts = {s.account for s in evidence if s.account != e.account and s.severity >= 0.3}
        sev = t0.score + 0.1 * len(other_channels) + (0.15 if other_accounts else 0.0)
        feats = list(t0.features)
        if other_channels:
            feats.append(f"corroborated_by_{'+'.join(sorted(other_channels))}")
        if other_accounts:
            feats.append(f"device_or_ip_flagged_on_{len(other_accounts)}_other_accounts")
        return SignalOut(severity=round(min(1.0, sev), 3), signal_type=feats[0] if feats else "anomaly",
                         step_hint=t0.step_hint, rationale="; ".join(feats)[:400])

    def handle(self, e: Event, t0: Tier0, profile_summary: str,
               known_device: bool = False) -> tuple[SignalRecord, list[SignalRecord], LLMResult | None]:
        from .coordinator import drop_contained
        self.invocations += 1
        evidence = self.memory.search_signals(self.agent_id, account=e.account, device=e.device, ip=e.ip,
                                              since_t=e.t - LOOKBACK)
        evidence = drop_contained(e, evidence, known_device)
        result = None
        out = self.heuristic(e, t0, evidence)
        if self.llm.is_fake and getattr(self.llm, "damp", 0.0):
            out.severity = round(max(t0.score - 0.15, out.severity - self.llm.damp), 3)
        if not self.llm.is_fake:
            user = (f"EVENT: {e.describe()}{untrusted(e.text)}\n"
                    f"TIER0 score={t0.score} features={t0.features}\n"
                    f"USER BASELINE: {profile_summary}\n"
                    f"RELATED SIGNALS FROM SHARED MEMORY (same account, device or IP):\n{evidence_block(evidence)}")
            result = self.llm.structured(model=self.model, system=self.system, user=user, schema=SIGNAL_SCHEMA,
                                         out_model=SignalOut, effort=self.effort, max_tokens=2048)
            if result is not None:
                llm_out: SignalOut = result.data  # type: ignore[assignment]
                # guardrail: an agent may raise risk freely but may not erase the tier-0 evidence
                llm_out.severity = round(max(llm_out.severity, t0.score - 0.15), 3)
                out = llm_out
        sig = SignalRecord(agent_id=self.agent_id, account=e.account, device=e.device, ip=e.ip,
                           channel=self.channel.value, event_type=e.type.value, severity=out.severity,
                           signal_type=out.signal_type.replace(" ", "_"), step_hint=out.step_hint, t=e.t, seq=e.seq,
                           rationale=out.rationale.replace("\n", " "), run_id=self.memory.run_id,
                           tags=",".join(tags_from_features(t0.features)))
        self.memory.add_signal(sig)
        return sig, evidence, result
