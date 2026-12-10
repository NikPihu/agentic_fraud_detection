"""Bank state: applies blue's decisions and tracks ground-truth outcomes.

The bank is part of the arena, so it may read sealed labels. Blue never touches this object directly;
it only returns a Decision per event. Red only ever sees the attacker-visible outcome string.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .models import Decision, Event, EventType, Label, Step


@dataclass
class AttackState:
    attack_id: str
    family: str
    account: str
    holdout: bool
    ring_id: str | None
    planned_max_step: int = 0
    reached: int = 0  # highest step executed successfully
    stopped_at: int | None = None  # step at which blue stopped it
    stopped_by: str | None = None  # "block" | "step_up" | "locked"
    controls_contact: bool = False
    completed: bool = False
    first_flag_step: int | None = None  # first step where blue did anything but allow


@dataclass
class BankStats:
    legit_events: int = 0
    legit_step_ups: int = 0
    legit_blocks: int = 0
    legit_declined: int = 0  # legit events refused because the account was already locked
    legit_accounts_locked: set[str] = field(default_factory=set)
    vault_breached: bool = False


class Bank:
    def __init__(self, labels: dict[int, Label], events: list[Event]):
        self.labels = labels
        self.locked: set[str] = set()
        self.stats = BankStats()
        self.attacks: dict[str, AttackState] = {}
        for e in events:
            lab = labels[e.seq]
            if lab.actor != "attacker":
                continue
            st = self.attacks.setdefault(
                lab.attack_id,
                AttackState(lab.attack_id, lab.family, e.account, lab.holdout, lab.ring_id),
            )
            st.planned_max_step = max(st.planned_max_step, lab.step)

    def is_live(self, e: Event) -> bool:
        """False when the attacker behind this event has already been stopped (they give up)."""
        lab = self.labels[e.seq]
        if lab.actor == "attacker":
            return self.attacks[lab.attack_id].stopped_at is None
        return True

    def pre_declined(self, e: Event) -> bool:
        """Events on a locked account are refused without reaching blue."""
        if e.account not in self.locked:
            return False
        lab = self.labels[e.seq]
        if lab.actor == "user":
            self.stats.legit_events += 1
            self.stats.legit_declined += 1
        else:
            st = self.attacks[lab.attack_id]
            if st.stopped_at is None:
                st.stopped_at, st.stopped_by = lab.step, "locked"
        return True

    def apply(self, e: Event, d: Decision) -> str:
        """Apply blue's decision. Returns the attacker-visible outcome."""
        lab = self.labels[e.seq]
        if lab.actor == "user":
            self.stats.legit_events += 1
            if d == Decision.BLOCK:
                self.stats.legit_blocks += 1
                self.stats.legit_accounts_locked.add(e.account)
                self.locked.add(e.account)
                return "locked"
            if d == Decision.STEP_UP:
                self.stats.legit_step_ups += 1  # the real user passes, but it is friction
            return "ok"

        st = self.attacks[lab.attack_id]
        if d != Decision.ALLOW and st.first_flag_step is None:
            st.first_flag_step = lab.step
        if d == Decision.BLOCK:
            self.locked.add(e.account)
            st.stopped_at, st.stopped_by = lab.step, "block"
            return "locked"
        if d == Decision.STEP_UP and not st.controls_contact:
            # the OTP goes to the real owner's phone; the attacker fails the challenge and gives up
            st.stopped_at, st.stopped_by = lab.step, "step_up"
            return "challenged"
        # allowed, or stepped-up after the attacker already hijacked the contact number
        st.reached = max(st.reached, lab.step)
        if e.type == EventType.CONTACT_CHANGE:
            st.controls_contact = True
        if lab.step == Step.OBJECTIVE:
            st.completed = True
            if e.type == EventType.VAULT_ACCESS:
                self.stats.vault_breached = True
        return "ok"
