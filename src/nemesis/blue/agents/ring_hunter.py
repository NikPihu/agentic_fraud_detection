"""Ring-hunter: a periodic sweep that links accounts sharing a suspicious device or IP.

Every SWEEP sim-minutes it reads the memory change feed (the signals written in this run, no remote call) and
indexes them by device and by IP. When one indicator with a medium-or-higher signal spans 2+ accounts within
LOOKBACK, it writes a `ring_link` signal to shared memory on each linked account, so the next event on any of them
arrives with the ring evidence already in memory, and puts them on the watchlist.

Why the change feed and not memory_search: finding every account that touched device X needs an exact match,
and memory search ranks by meaning (on the live Meko run, 55 device/IP searches found 0 rings). Indexing the
feed costs no searches. In private-memory mode the ring-hunter only sees its own writes, so it finds nothing,
which keeps that baseline honest.
"""
from __future__ import annotations

from collections import defaultdict

from ...memory.base import MemoryBackend, SignalRecord

SWEEP = 6 * 60
LOOKBACK = 72 * 60
RING_SEVERITY = 0.6
IGNORED = {"step_up_passed", "ring_link"}


class RingHunter:
    agent_id = "ring-hunter"

    def __init__(self, memory: MemoryBackend):
        self.memory = memory
        self.last_sweep = None
        self.linked: set[tuple[str, str]] = set()  # (account, indicator) already written
        self.searches = 0                          # kept for reporting; the feed index needs none
        self.rings_found = 0
        self._rings: set[str] = set()

    def due(self, t: int) -> bool:
        if self.last_sweep is None:
            self.last_sweep = t
            return False
        return t - self.last_sweep >= SWEEP

    def sweep(self, t: int) -> set[str]:
        """Returns accounts newly linked to a ring."""
        self.last_sweep = t
        feed = [s for s in self.memory.recent_writes(t - LOOKBACK)
                if s.agent_id != self.agent_id and s.signal_type not in IGNORED
                and (self.memory.shared or s.agent_id == self.agent_id)]
        index: dict[tuple[str, str], list[SignalRecord]] = defaultdict(list)
        for s in feed:
            if s.severity >= 0.3:
                index[("device", s.device)].append(s)
                index[("ip", s.ip)].append(s)
        newly: set[str] = set()
        for (kind, val), sigs in index.items():
            if max(s.severity for s in sigs) < 0.4:
                continue
            accounts = sorted({s.account for s in sigs})
            if len(accounts) < 2:
                continue
            if f"{kind}:{val}" not in self._rings:
                self._rings.add(f"{kind}:{val}")
                self.rings_found += 1
            for acct in accounts:
                if (acct, val) in self.linked:
                    continue
                self.linked.add((acct, val))
                newly.add(acct)
                last = max((s for s in sigs if s.account == acct), key=lambda s: (s.t, s.seq))
                self.memory.add_signal(SignalRecord(
                    agent_id=self.agent_id, account=acct, device=last.device, ip=last.ip, channel=last.channel,
                    event_type="ring_link", severity=RING_SEVERITY, signal_type="ring_link", step_hint=1, t=t,
                    seq=last.seq, run_id=self.memory.run_id, tags="ring",
                    rationale=f"{kind} {val} seen on {len(accounts)} accounts: {', '.join(accounts[:6])}"))
        return newly
