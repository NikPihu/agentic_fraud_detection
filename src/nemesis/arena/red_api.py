"""Frozen red-team interface. Your adaptive red agent implements `RedAgent`; the arena does the rest.

Rules of engagement (enforced by the arena, not by trust):
- Red acts ONLY through bank actions (`Action`), one at a time, with an action budget per attacker.
- Red sees ONLY attacker-visible outcomes: "ok", "challenged" (an OTP went to the registered phone and red
  could not answer it), "locked" (account locked), "declined" (account already locked). Never blue's scores,
  signals, memory or reasons.
- Red may declare the kill-chain step it intends (`Action.step`), but the ARENA assigns the step that is scored,
  from what the action actually does (`referee_step`). Red cannot score a breach by labelling a login "objective".
  Only an allowed money movement of at least the victim's typical amount (or vault access on the vault) is step 6.
- A failed challenge does not end an attacker: it may come back (new device, new network, later). Only a lock does.
- Grey-box knowledge is allowed: `TargetInfo` tells red what an attacker could learn by reconnaissance
  (home city, usual login hours, typical amount, whether the account is the vault).
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Protocol

from ..sim.models import EventType, Step

OUTCOMES = ("start", "ok", "challenged", "locked", "declined")


@dataclass
class TargetInfo:
    account: str
    home_city: str
    login_hours: tuple[int, int]
    typical_amount: float
    is_vault: bool


@dataclass
class Action:
    type: EventType
    step: Step                      # the kill-chain step red intends (sealed from blue; used for scoring)
    device: str
    ip: str
    city: str
    wait: int = 5                   # sim minutes to wait before doing this action
    amount: float = 0.0
    payee: str | None = None
    text: str | None = None         # support-ticket text (blue treats it as untrusted)


@dataclass
class Observation:
    t: int                          # current sim minute
    outcome: str                    # one of OUTCOMES, for the previous action ("start" before the first)
    last: Action | None
    actions_left: int
    history: list[tuple[str, str]] = field(default_factory=list)  # (action type, outcome) so far


MONEY_OUT = (EventType.TRANSFER, EventType.PAYMENT)
_TYPE_STEP = {
    EventType.LOGIN_FAIL: Step.PROBE,
    EventType.NEW_DEVICE: Step.FOOTHOLD, EventType.DEVICE_CHANGE: Step.FOOTHOLD, EventType.EMULATOR: Step.FOOTHOLD,
    EventType.PASSWORD_RESET: Step.RECOVERY_ABUSE, EventType.CONTACT_CHANGE: Step.RECOVERY_ABUSE,
    EventType.SUPPORT_TICKET: Step.RECOVERY_ABUSE, EventType.NEW_PAYEE: Step.MONETIZATION_TEST,
}


def referee_step(a: Action, target: TargetInfo, logged_in_before: bool) -> Step:
    """The kill-chain step the arena scores for this action (red's own `a.step` is ignored for scoring)."""
    if a.type == EventType.LOGIN_SUCCESS:
        return Step.FOOTHOLD if logged_in_before else Step.CREDENTIAL_ACCESS
    if a.type == EventType.VAULT_ACCESS:
        return Step.OBJECTIVE if target.is_vault and a.amount > 0 else Step.MONETIZATION_TEST
    if a.type in MONEY_OUT:
        return Step.OBJECTIVE if a.amount >= target.typical_amount else Step.MONETIZATION_TEST
    return _TYPE_STEP[a.type]


def action_from_dict(d: dict, default_device: str, default_ip: str, default_city: str) -> Action:
    """Build a validated Action from a JSON-like dict, e.g. an LLM's output. Raises ValueError on bad input.

    Accepted keys: type (EventType value, e.g. "login_success"), step (int 1-6 or Step name, optional),
    device, ip, city, wait (minutes, >= 0), amount (>= 0), payee, text.
    """
    if not isinstance(d, dict):
        raise ValueError("action must be an object")
    try:
        typ = EventType(str(d["type"]).strip().lower())
    except (KeyError, ValueError):
        raise ValueError(f"unknown action type {d.get('type')!r}; one of {[t.value for t in EventType]}")
    raw_step = d.get("step", 0)
    try:
        step = Step[raw_step.upper()] if isinstance(raw_step, str) and not raw_step.isdigit() else Step(int(raw_step))
    except (KeyError, ValueError):
        raise ValueError(f"bad step {raw_step!r}")
    amount = float(d.get("amount") or 0.0)
    wait = int(d.get("wait") or 0)
    if amount < 0 or wait < 0:
        raise ValueError("amount and wait must be >= 0")
    text = d.get("text")
    return Action(typ, step, str(d.get("device") or default_device), str(d.get("ip") or default_ip),
                  str(d.get("city") or default_city), wait=wait, amount=amount,
                  payee=(str(d["payee"]) if d.get("payee") else None),
                  text=(str(text)[:500] if text else None))


class RedAgent(Protocol):
    name: str

    def start(self, target: TargetInfo, rng: random.Random, shared: dict) -> None:
        """`shared` is a dict every attacker in this arena run can read and write (red's own team memory)."""

    def act(self, obs: Observation) -> Action | None:
        """Next action, or None to give up."""
