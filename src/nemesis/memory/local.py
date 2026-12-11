"""In-process memory backend for offline runs, tests and dry-run call estimates.

It charges the budget exactly as the Meko backend would, so `--dry-run` predicts real Meko usage.
"""
from __future__ import annotations

from collections import defaultdict

from .base import MemoryBackend, SignalRecord


class LocalMemory(MemoryBackend):
    name = "local"

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._signals: list[SignalRecord] = []
        self._by_id: dict[str, SignalRecord] = {}
        self._cases: dict[str, list[dict]] = defaultdict(list)
        self._cases_opened: set[str] = set()

    def add_signal(self, sig: SignalRecord) -> str:
        self.budget.charge_meko("memory_add")
        sig.id = f"mem-{len(self._signals)}"
        self._signals.append(sig)
        self._by_id[sig.id] = sig
        self._journaled(sig)
        return sig.id

    def search_signals(self, requester, *, account=None, device=None, ip=None, since_t=None, limit=25):
        self.budget.charge_meko("memory_search")
        out = []
        for s in self._signals:
            if not self.shared and s.agent_id != requester:
                continue
            if not ((account and s.account == account) or (device and s.device == device) or (ip and s.ip == ip)):
                continue
            if since_t is not None and s.t < since_t:
                continue
            out.append(s)
        out.sort(key=lambda s: (s.t, s.seq))
        return out[-limit:]

    def get_by_id(self, memory_id):
        self.budget.charge_meko("memory_get_by_id")
        return self._by_id.get(memory_id)

    def append_case(self, account, agent_id, summary, decision_json, reasoning, plan):
        if account not in self._cases_opened:
            self.budget.charge_meko("conversation_create")
            self._cases_opened.add(account)
        self.budget.charge_meko("conversation_add_message")
        self._cases[account].append({"agent_id": agent_id, "input": summary, "output": decision_json,
                                     "reasoning": reasoning, "plan": plan})

    def read_case(self, account):
        return list(self._cases.get(account, []))
