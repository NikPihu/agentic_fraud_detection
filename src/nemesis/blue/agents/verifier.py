"""Verifier: argues the innocent explanation before blue challenges or blocks a customer (cuts false positives).

It runs only when the coordinator's decision is stricter than the guardrail floor (otherwise it could not change
anything, so the call is skipped). It may soften by one level, never below the floor, and never for the
situations where a wrong allow is most expensive.
"""
from __future__ import annotations

from pathlib import Path

from ...memory.base import SignalRecord
from ...sim.models import Decision, Event, EventType
from ..rules import Profile, Tier0
from ..schemas import VERIFIER_SCHEMA, VerifierOut
from .channel import evidence_block, untrusted

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
SOFTER = {Decision.BLOCK: Decision.STEP_UP, Decision.STEP_UP: Decision.ALLOW, Decision.ALLOW: Decision.ALLOW}
RANK = {Decision.ALLOW: 0, Decision.STEP_UP: 1, Decision.BLOCK: 2}


class Verifier:
    agent_id = "verifier"

    def __init__(self, llm, model: str, effort: str = "low"):
        self.llm, self.model, self.effort = llm, model, effort
        self.system = (PROMPTS / "verifier.md").read_text(encoding="utf-8")
        self.invocations = 0
        self.softened = 0

    @staticmethod
    def hard_no(e: Event, t0: Tier0, signals: list[SignalRecord]) -> str | None:
        """Cases the verifier may never soften."""
        tags = set()
        for s in signals:
            if s.account == e.account and s.device == e.device:
                tags |= s.tag_set()
        if "instruction_text" in tags:
            return "instruction-like text on this account"
        if e.type in (EventType.TRANSFER, EventType.VAULT_ACCESS) and t0.amount_ratio >= 5:
            return "large money movement"
        if any(s.account == e.account and s.event_type in ("contact_change", "password_reset")
               and "unknown_device" in s.tag_set() for s in signals):
            return "recovery change from an unknown device"
        return None

    def heuristic(self, e: Event, profile: Profile, signals: list[SignalRecord]) -> VerifierOut:
        known_dev, known_ip = e.device in profile.devices, e.ip in profile.ips
        own = [s for s in signals if s.account == e.account]
        verified = any(s.signal_type == "step_up_passed" and s.device == e.device for s in own)
        risky_devices = {s.device for s in own if "unknown_device" in s.tag_set() and s.severity >= 0.3}
        if verified:
            return VerifierOut(innocent_explanation="customer already passed an OTP on this device",
                               confidence=0.9, recommend="allow")
        if known_dev and known_ip:
            return VerifierOut(innocent_explanation="established device and network; the risk comes from other "
                               "devices' signals", confidence=0.8, recommend="allow")
        if known_dev and not risky_devices - {e.device}:
            return VerifierOut(innocent_explanation="established device from a new network (travel / hotel); no "
                               "unknown device involved", confidence=0.75, recommend="allow")
        lost_phone = (any(s.event_type == "contact_change" and "unknown_device" not in s.tag_set() for s in own)
                      and e.type in (EventType.NEW_DEVICE, EventType.LOGIN_SUCCESS) and known_ip)
        if lost_phone:
            # plausible, but a new phone should still be verified once: a passed OTP is what clears the evidence
            return VerifierOut(innocent_explanation="lost-phone flow: contact change from an established device, "
                               "new phone on the usual network; verify the new phone once", confidence=0.75,
                               recommend="step_up")
        return VerifierOut(innocent_explanation="none", confidence=0.1, recommend="block")

    def review(self, e: Event, t0: Tier0, profile: Profile, signals: list[SignalRecord],
               proposed: Decision, floor: Decision, coordinator_why: str) -> tuple[Decision, dict]:
        self.invocations += 1
        blocked_by = self.hard_no(e, t0, signals)
        out, source = self.heuristic(e, profile, signals), "rules"
        if blocked_by is None and not self.llm.is_fake:
            user = (f"PROPOSED: {proposed.value} (floor {floor.value})\nCOORDINATOR SAID: {coordinator_why}\n"
                    f"EVENT: {e.describe()}{untrusted(e.text)}\n"
                    f"DEVICE KNOWN TO CUSTOMER: {e.device in profile.devices}; NETWORK KNOWN: {e.ip in profile.ips}; "
                    f"CITY KNOWN: {e.city in profile.cities}\nCUSTOMER BASELINE: {profile.summary()}\n"
                    f"EVIDENCE:\n{evidence_block(signals)}")
            res = self.llm.structured(model=self.model, system=self.system, user=user, schema=VERIFIER_SCHEMA,
                                      out_model=VerifierOut, effort=self.effort, max_tokens=1500)
            if res is not None:
                out, source = res.data, "llm"  # type: ignore[assignment]
        final = proposed
        if blocked_by is None and out.confidence >= 0.7 and RANK[Decision(out.recommend)] < RANK[proposed]:
            final = SOFTER[proposed]
            if RANK[final] < RANK[floor]:
                final = floor
        if final != proposed:
            self.softened += 1
        return final, {"verifier": {"proposed": proposed.value, "final": final.value, "source": source,
                                    "innocent_explanation": out.innocent_explanation, "confidence": out.confidence,
                                    "not_allowed_because": blocked_by}}
