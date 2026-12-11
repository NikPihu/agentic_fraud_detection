"""Memory backend interface. Blue agents interact with each other ONLY through this interface."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass

from ..budget import Budget


@dataclass
class SignalRecord:
    agent_id: str
    account: str
    device: str
    ip: str
    channel: str
    event_type: str
    severity: float
    signal_type: str
    step_hint: int
    t: int
    seq: int
    rationale: str
    run_id: str
    id: str | None = None
    tags: str = ""  # comma-separated behaviour tags from tier 0 (LLM-independent); used for pattern matching

    def tag_set(self) -> frozenset[str]:
        return frozenset(t for t in self.tags.split(",") if t)

    def to_text(self) -> str:
        """Explicit structured line, so memory extraction can't blur the fields we depend on."""
        return (
            f"[t={self.t} seq={self.seq}] {self.agent_id}: {self.event_type} on account={self.account} "
            f"device={self.device} ip={self.ip} channel={self.channel} severity={self.severity:.2f} "
            f"signal={self.signal_type} step_hint={self.step_hint} tags={self.tags or '-'} :: {self.rationale}"
        )

    def metadata(self) -> dict:
        d = asdict(self)
        d.pop("id")
        d.pop("rationale")
        return d

    _RX = re.compile(
        r"\[t=(?P<t>-?\d+) seq=(?P<seq>-?\d+)\] (?P<agent_id>[\w-]+): (?P<event_type>\w+) on account=(?P<account>\S+) "
        r"device=(?P<device>\S+) ip=(?P<ip>\S+) channel=(?P<channel>\w+) severity=(?P<severity>[\d.]+) "
        r"signal=(?P<signal_type>\S+) step_hint=(?P<step_hint>\d+)(?: tags=(?P<tags>\S+))? :: (?P<rationale>.*)",
        re.S,
    )

    @classmethod
    def from_text(cls, text: str, run_id: str = "", id: str | None = None) -> "SignalRecord | None":
        m = cls._RX.search(text or "")
        if not m:
            return None
        g = m.groupdict()
        return cls(agent_id=g["agent_id"], account=g["account"], device=g["device"], ip=g["ip"],
                   channel=g["channel"], event_type=g["event_type"], severity=float(g["severity"]),
                   signal_type=g["signal_type"], step_hint=int(g["step_hint"]), t=int(g["t"]),
                   seq=int(g["seq"]), rationale=g["rationale"].strip(), run_id=run_id, id=id,
                   tags="" if g.get("tags") in (None, "-") else g["tags"])


class MemoryBackend(ABC):
    """`shared=False` = baseline (c): each agent can recall only what it wrote itself."""

    name = "base"

    def __init__(self, budget: Budget, run_id: str, shared: bool = True):
        self.budget = budget
        self.run_id = run_id
        self.shared = shared
        self._journal: list[SignalRecord] = []

    @abstractmethod
    def add_signal(self, sig: SignalRecord) -> str: ...

    @abstractmethod
    def search_signals(self, requester: str, *, account: str | None = None, device: str | None = None,
                       ip: str | None = None, since_t: int | None = None, limit: int = 25) -> list[SignalRecord]: ...

    @abstractmethod
    def get_by_id(self, memory_id: str) -> SignalRecord | None: ...

    @abstractmethod
    def append_case(self, account: str, agent_id: str, summary: str, decision_json: str,
                    reasoning: str, plan: str) -> None: ...

    @abstractmethod
    def read_case(self, account: str) -> list[dict]: ...

    def recent_writes(self, since_t: int) -> list[SignalRecord]:
        """Change feed of signals written by this process since sim time `since_t` (no remote call).
        Lets periodic agents (ring-hunter) see what is new without spending a search on it."""
        return [s for s in self._journal if s.t >= since_t]

    def _journaled(self, sig: SignalRecord) -> None:
        self._journal.append(sig)

    def record_tokens(self, account: str, model: str, input_tokens: int, output_tokens: int) -> None:
        """Optional; backends that can store token usage natively override this."""

    def close(self) -> None:
        pass
