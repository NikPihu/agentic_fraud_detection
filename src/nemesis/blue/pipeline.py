"""Blue pipeline: event -> tier-0 -> channel agent -> (maybe) coordinator -> decision.

Agents never call each other; they share information only through the memory backend.
"""
from __future__ import annotations

from collections import Counter

from ..memory.base import MemoryBackend, SignalRecord
from ..sim.models import Channel, Decision, Event
from .agents.channel import ChannelAgent
from .agents.coordinator import VERIFIED, Coordinator
from .rules import Baselines

TRUST_AFTER = 2  # a new device/IP is learned after this many allowed, low-severity uses


class BluePipeline:
    def __init__(self, history: list[Event], memory: MemoryBackend, llm, channel_model: str,
                 coordinator_model: str, channel_effort: str = "low", coordinator_effort: str = "medium"):
        self.memory = memory
        self.baselines = Baselines(history)
        self.agents = {c: ChannelAgent(c, memory, llm, channel_model, channel_effort) for c in Channel}
        self.coordinator = Coordinator(memory, llm, coordinator_model, coordinator_effort)
        self.watch: set[str] = set()
        self.trust: Counter = Counter()
        self.traces: list[dict] = []
        self.escalated = 0

    def handle(self, e: Event) -> Decision:
        t0 = self.baselines.score(e)
        if not t0.escalate and e.account not in self.watch:
            if t0.score < 0.3:
                self.baselines.learn(e)
            return Decision.ALLOW

        self.escalated += 1
        profile = self.baselines.p[e.account].summary()
        sig, evidence, _ = self.agents[e.channel].handle(e, t0, profile)
        known = e.device in self.baselines.p[e.account].devices
        a = self.coordinator.assess(e, t0, sig, evidence, known_device=known)
        if not a.triggers(sig, t0):
            decision = Decision.ALLOW
        else:
            decision, trace = self.coordinator.decide(e, t0, sig, evidence, a)
            self.traces.append(trace)
        if decision != Decision.ALLOW or a.risk >= 0.6:
            self.watch.add(e.account)
        elif sig.severity < 0.6:
            self.trust[(e.account, e.device, e.ip)] += 1
            if self.trust[(e.account, e.device, e.ip)] >= TRUST_AFTER:
                self.baselines.learn(e)
        return decision

    def feedback(self, e: Event, decision: Decision, outcome: str) -> None:
        """Bank outcome of a step-up. Passing an OTP proves possession of the registered phone, so the device
        is learned and a verification marker goes to shared memory (one write)."""
        if decision != Decision.STEP_UP or outcome != "ok":
            return
        self.baselines.learn(e)
        self.memory.add_signal(SignalRecord(
            agent_id="coordinator", account=e.account, device=e.device, ip=e.ip, channel=e.channel.value,
            event_type=e.type.value, severity=0.0, signal_type=VERIFIED, step_hint=0, t=e.t, seq=e.seq,
            rationale="customer passed OTP step-up on registered contact", run_id=self.memory.run_id))

    def stats(self) -> dict:
        return {
            "escalated_events": self.escalated,
            "channel_agent_calls": {a.agent_id: a.invocations for a in self.agents.values()},
            "coordinator_calls": self.coordinator.invocations,
            "est_llm_calls_if_real": sum(a.invocations for a in self.agents.values()) + self.coordinator.invocations,
            "watchlist_accounts": len(self.watch),
        }
