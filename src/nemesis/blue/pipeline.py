"""Blue pipeline: event -> tier-0 -> channel agent -> (maybe) coordinator -> (maybe) verifier -> decision.

Agents never call each other; they share information only through the memory backend. Every event gets a
one-line explanation in `decision_log` (including the ~89% that tier 0 allows without spending anything).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..memory.base import MemoryBackend, SignalRecord
from ..sim.models import Channel, Decision, Event, EventType, stricter
from .agents.channel import ChannelAgent
from .agents.coordinator import CONTAINED, LARGE_RATIO, VERIFIED, Coordinator
from .agents.ring_hunter import RingHunter
from .agents.verifier import Verifier
from .patterns import Pattern
from .rules import Baselines, Tier0, tags_from_features

# A new device/IP becomes "normal" only after clean, allowed use on TRUST_DAYS different days (at least
# TRUST_USES uses, at least one of them from a network the customer already uses), or after the customer passes
# an OTP step-up on it. Quick trust is exactly what
# trust-poisoning and mimicry attackers exploit: two quiet sessions used to be enough.
TRUST_USES = 3
TRUST_DAYS = 2
DAY = 24 * 60
# Never learned from: enrolling a device or changing recovery details is not evidence that the device is the owner's.
NO_TRUST_FROM = {EventType.NEW_DEVICE, EventType.DEVICE_CHANGE, EventType.EMULATOR,
                 EventType.PASSWORD_RESET, EventType.CONTACT_CHANGE}


@dataclass
class BlueConfig:
    policy: str = "agents"            # "agents" | "rules-only" (baseline a: single-event rules, no memory, no LLM)
    verifier: bool = True
    ring_hunter: bool = True
    patterns: list[Pattern] = field(default_factory=list)   # learned patterns (empty = no learning)
    playbooks: dict[str, str] = field(default_factory=dict)  # pattern id -> playbook citation
    playbook_lookup: object = None    # optional callable(Pattern) -> citation (Meko knowledge base)
    channel_effort: str = "low"
    coordinator_effort: str = "medium"

    def label(self) -> str:
        if self.policy == "rules-only":
            return "rules-only"
        parts = ["agents"]
        parts += ["verifier"] if self.verifier else []
        parts += ["ring"] if self.ring_hunter else []
        parts += [f"patterns{sum(p.status == 'promoted' for p in self.patterns)}"] if self.patterns else []
        return "+".join(parts)


class BluePipeline:
    def __init__(self, history: list[Event], memory: MemoryBackend, llm, channel_model: str,
                 coordinator_model: str, config: BlueConfig | None = None):
        self.cfg = config or BlueConfig()
        self.memory = memory
        self.baselines = Baselines(history)
        self.agents = {c: ChannelAgent(c, memory, llm, channel_model, self.cfg.channel_effort) for c in Channel}
        self.coordinator = Coordinator(memory, llm, coordinator_model, self.cfg.coordinator_effort,
                                       patterns=self.cfg.patterns, playbooks=self.cfg.playbooks,
                                       playbook_lookup=self.cfg.playbook_lookup)
        self.verifier = Verifier(llm, channel_model) if self.cfg.verifier else None
        self.ring = RingHunter(memory) if self.cfg.ring_hunter else None
        self.watch: set[str] = set()
        self.trust: dict[tuple, list[int]] = defaultdict(list)  # (account, device) -> times of clean uses
        # devices enrolled from a network the user never used: trusted only after a passed OTP, never passively
        self.needs_verification: set[tuple[str, str]] = set()
        self.seen_on_home_net: set[tuple[str, str]] = set()  # (account, device) used from a known IP
        self.traces: list[dict] = []      # coordinator decisions (also written to Meko case conversations)
        self.signal_log: list[dict] = []  # every channel-agent signal, for local debugging and walkthroughs
        self.decision_log: list[dict] = []  # one explanation per event, allows included
        self.escalated = 0

    # ------------------------------------------------------------------
    def _explain(self, e: Event, t0: Tier0, decision: Decision, by: str, why: str, **extra) -> None:
        self.decision_log.append({"seq": e.seq, "t": e.t, "account": e.account, "event": e.type.value,
                                  "decision": decision.value, "by": by, "tier0": t0.score,
                                  "tags": tags_from_features(t0.features), "why": why, **extra})

    def _rules_only(self, e: Event, t0: Tier0) -> Decision:
        """Baseline (a): judge each event alone. Same tier-0 scores, no memory, no agents, no LLM."""
        d = Decision.ALLOW
        if t0.score >= 0.85:
            d = Decision.BLOCK
        elif t0.score >= 0.6:
            d = Decision.STEP_UP
        if e.type == EventType.VAULT_ACCESS or (e.type == EventType.TRANSFER and t0.amount_ratio >= LARGE_RATIO):
            d = stricter(d, Decision.STEP_UP)
        if t0.score < 0.3:
            self.baselines.learn(e)
        self._explain(e, t0, d, "rules-only", f"single-event score {t0.score} {t0.features}")
        return d

    def handle(self, e: Event) -> Decision:
        if self.ring and self.ring.due(e.t):
            self.watch |= self.ring.sweep(e.t)
        t0 = self.baselines.score(e)
        if self.cfg.policy == "rules-only":
            return self._rules_only(e, t0)
        # vault access is never decided by tier 0 alone: it always reaches the coordinator, whose guardrail
        # floors it at step-up (found by the arena: a quiet vault access used to pass with score 0.3)
        if not t0.escalate and e.account not in self.watch and e.type != EventType.VAULT_ACCESS:
            if t0.score < 0.3:
                self.baselines.learn(e)
            self._explain(e, t0, Decision.ALLOW, "tier0",
                          f"score {t0.score} below escalation threshold" + (f" ({', '.join(t0.features)})" if t0.features else ""))
            return Decision.ALLOW

        self.escalated += 1
        profile = self.baselines.p[e.account]
        known = e.device in profile.devices
        sig, evidence, _ = self.agents[e.channel].handle(e, t0, profile.summary(), known_device=known)
        a = self.coordinator.assess(e, t0, sig, evidence, known_device=known)
        trace = None
        if not a.triggers(sig, t0):
            decision, by = Decision.ALLOW, sig.agent_id
            why = f"signal severity {sig.severity}, account risk {a.risk} below action thresholds"
        else:
            decision, trace = self.coordinator.decide(e, t0, sig, evidence, a)
            by, why = "coordinator", trace["rationale"][:300]
            if self.verifier and decision != Decision.ALLOW and decision != a.floor:
                final, vinfo = self.verifier.review(e, t0, profile, evidence + [sig], decision, a.floor,
                                                    trace["rationale"])
                trace.update(vinfo)
                if final != decision:
                    by, why = "verifier", f"softened {decision.value}->{final.value}: " \
                                          f"{vinfo['verifier']['innocent_explanation']}"
                    decision = final
                    trace["decision"] = final.value
            self.coordinator.write_trace(e, t0, trace)
            self.traces.append(trace)

        if e.type == EventType.NEW_DEVICE and "enrolled_from_unknown_ip" in t0.features:
            self.needs_verification.add((e.account, e.device))
        learned = False
        if decision != Decision.ALLOW or a.risk >= 0.6:
            self.watch.add(e.account)
        elif sig.severity < 0.6 and e.type not in NO_TRUST_FROM and (e.account, e.device) not in self.needs_verification:
            uses = self.trust[(e.account, e.device)]
            uses.append(e.t)
            if e.ip in profile.ips:
                self.seen_on_home_net.add((e.account, e.device))
            # passive trust also needs at least one use from a network the customer already uses: a device that
            # only ever appears from unknown networks gets trusted only through a passed OTP (found by the arena:
            # three quiet proxy logins on three days used to make an attacker's device "normal")
            if len(uses) >= TRUST_USES and len({u // DAY for u in uses}) >= TRUST_DAYS \
                    and (e.account, e.device) in self.seen_on_home_net:
                self.baselines.learn(e)
                learned = True
        self.signal_log.append({
            "seq": e.seq, "t": e.t, "account": e.account, "event": e.type.value, "agent": sig.agent_id,
            "tier0": t0.score, "features": t0.features, "tags": sig.tags, "severity": sig.severity,
            "signal_type": sig.signal_type, "step_hint": sig.step_hint, "risk": a.risk,
            "coordinator": trace is not None, "decision": decision.value, "trusted_device_now": learned,
            "memory_id": sig.id, "evidence_n": len(evidence), "pattern": a.pattern.pattern.id if a.pattern else None})
        self._explain(e, t0, decision, by, why, escalated=True, risk=a.risk, memory_id=sig.id,
                      pattern=a.pattern.pattern.id if a.pattern else None)
        return decision

    def feedback(self, e: Event, decision: Decision, outcome: str) -> None:
        """Bank outcome of a step-up. Passing an OTP proves possession of the registered phone, so the device
        is learned and a verification marker goes to shared memory (one write)."""
        if decision != Decision.STEP_UP or self.cfg.policy == "rules-only":
            return
        if outcome == "challenged":  # OTP failed: whoever holds this device is not the customer
            self.memory.add_signal(SignalRecord(
                agent_id="coordinator", account=e.account, device=e.device, ip=e.ip, channel=e.channel.value,
                event_type=e.type.value, severity=0.9, signal_type=CONTAINED, step_hint=0, t=e.t, seq=e.seq,
                rationale="OTP step-up failed on this device: treat it as attacker-held; incident contained",
                run_id=self.memory.run_id, tags="otp_failed"))
            return
        if outcome != "ok":
            return
        self.needs_verification.discard((e.account, e.device))
        self.baselines.learn(e)
        self.memory.add_signal(SignalRecord(
            agent_id="coordinator", account=e.account, device=e.device, ip=e.ip, channel=e.channel.value,
            event_type=e.type.value, severity=0.0, signal_type=VERIFIED, step_hint=0, t=e.t, seq=e.seq,
            rationale="customer passed OTP step-up on registered contact", run_id=self.memory.run_id))

    def stats(self) -> dict:
        llm_calls = sum(a.invocations for a in self.agents.values()) + self.coordinator.invocations
        verifier_calls = self.verifier.invocations if self.verifier else 0
        return {
            "config": self.cfg.label(),
            "escalated_events": self.escalated,
            "channel_agent_calls": {a.agent_id: a.invocations for a in self.agents.values()},
            "coordinator_calls": self.coordinator.invocations,
            "verifier_calls": verifier_calls,
            "verifier_softened": self.verifier.softened if self.verifier else 0,
            "ring_searches": self.ring.searches if self.ring else 0,
            "rings_found": self.ring.rings_found if self.ring else 0,
            "pattern_hits": self.coordinator.pattern_hits,
            "est_llm_calls_if_real": llm_calls + verifier_calls,
            "watchlist_accounts": len(self.watch),
        }
