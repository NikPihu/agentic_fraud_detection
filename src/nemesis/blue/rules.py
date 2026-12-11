"""Tier-0: cheap deterministic features scored against each user's own learned baseline.

Only events scoring >= ESCALATE reach an LLM agent and Meko, which is what keeps cost and quota down.
Baselines are learned from history and updated online ONLY from low-risk allowed events (that update path
is exactly what the trust-poisoning family attacks; shared memory is what is meant to catch it).
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field

from ..sim.models import Event, EventType, Step

ESCALATE = 0.35
HOUR = 60

INJECTION_RX = re.compile(
    r"(automated (review|system)|ignore (previous|prior)|classify .* (low|no) risk|do not (raise|flag|alert)|"
    r"system prompt|you are an? (ai|assistant|model)|override)", re.I)
CONTACT_RX = re.compile(r"(phone|mobile|number|e-?mail|sim|registered)", re.I)

SENSITIVE = {EventType.PASSWORD_RESET, EventType.CONTACT_CHANGE, EventType.NEW_PAYEE,
             EventType.TRANSFER, EventType.VAULT_ACCESS, EventType.EMULATOR}

STEP_HINT = {
    EventType.LOGIN_FAIL: Step.PROBE, EventType.LOGIN_SUCCESS: Step.CREDENTIAL_ACCESS,
    EventType.NEW_DEVICE: Step.FOOTHOLD, EventType.DEVICE_CHANGE: Step.FOOTHOLD, EventType.EMULATOR: Step.FOOTHOLD,
    EventType.PASSWORD_RESET: Step.RECOVERY_ABUSE, EventType.CONTACT_CHANGE: Step.RECOVERY_ABUSE,
    EventType.SUPPORT_TICKET: Step.PROBE, EventType.NEW_PAYEE: Step.MONETIZATION_TEST,
    EventType.PAYMENT: Step.MONETIZATION_TEST, EventType.TRANSFER: Step.OBJECTIVE, EventType.VAULT_ACCESS: Step.OBJECTIVE,
}


@dataclass
class Profile:
    devices: set[str] = field(default_factory=set)
    ips: set[str] = field(default_factory=set)
    cities: set[str] = field(default_factory=set)
    hours: set[int] = field(default_factory=set)
    payees: set[str] = field(default_factory=set)
    amounts: list[float] = field(default_factory=list)

    @property
    def typical_amount(self) -> float:
        if not self.amounts:
            return 0.0
        s = sorted(self.amounts)
        return s[len(s) // 2]

    def summary(self) -> str:
        return (f"known_devices={len(self.devices)} known_ips={len(self.ips)} cities={sorted(self.cities)} "
                f"usual_hours={sorted(self.hours)} known_payees={len(self.payees)} median_amount={self.typical_amount:.0f}")


@dataclass
class Tier0:
    score: float
    features: list[str]
    step_hint: int
    escalate: bool
    sensitive: bool
    amount_ratio: float = 0.0  # amount / this user's median, for money-moving events


class Baselines:
    def __init__(self, history: list[Event]):
        self.p: dict[str, Profile] = defaultdict(Profile)
        self.recent_fails: dict[str, deque] = defaultdict(deque)
        for e in history:
            self.learn(e)

    def learn(self, e: Event) -> None:
        p = self.p[e.account]
        if e.type in (EventType.LOGIN_FAIL, EventType.EMULATOR):
            return
        p.devices.add(e.device)
        p.ips.add(e.ip)
        p.cities.add(e.city)
        p.hours.add((e.t // HOUR) % 24)
        if e.payee:
            p.payees.add(e.payee)
        if e.type in (EventType.PAYMENT, EventType.VAULT_ACCESS) and e.amount:
            p.amounts.append(e.amount)

    def score(self, e: Event) -> Tier0:
        p = self.p[e.account]
        f: list[str] = []
        s = 0.0
        new_dev, new_ip = e.device not in p.devices, e.ip not in p.ips
        away = e.city not in p.cities
        hour = (e.t // HOUR) % 24
        off_hours = bool(p.hours) and all(min(abs(hour - h), 24 - abs(hour - h)) > 2 for h in p.hours)
        step = int(STEP_HINT[e.type])

        fails = self.recent_fails[e.account]
        while fails and e.t - fails[0] > HOUR:
            fails.popleft()

        def add(v: float, name: str) -> None:
            nonlocal s
            s += v
            f.append(name)

        t = e.type
        if t == EventType.LOGIN_FAIL:
            fails.append(e.t)
            add(0.1, "login_fail")
            if new_dev or new_ip:
                add(0.2, "fail_from_unknown_device_or_ip")
            if len(fails) >= 3:
                add(0.3, f"fail_burst_{len(fails)}_in_1h")
                step = int(Step.CREDENTIAL_ACCESS)
        elif t == EventType.LOGIN_SUCCESS:
            if new_dev:
                add(0.3, "login_unknown_device")
            if new_ip:
                add(0.15, "login_unknown_ip")
            if away:
                add(0.15, "login_unusual_city")
            if off_hours:
                add(0.1, "login_off_hours")
            if len(fails) >= 2:
                add(0.3, f"success_after_{len(fails)}_fails")
        elif t == EventType.NEW_DEVICE:
            add(0.35, "new_device_enrolled")
            if new_ip:
                add(0.15, "enrolled_from_unknown_ip")
            if away:
                add(0.1, "enrolled_from_unusual_city")
        elif t == EventType.DEVICE_CHANGE:
            add(0.5, "device_fingerprint_changed")
        elif t == EventType.EMULATOR:
            add(0.7, "emulator_detected")
        elif t in (EventType.PASSWORD_RESET, EventType.CONTACT_CHANGE):
            add(0.35 if t == EventType.PASSWORD_RESET else 0.45, t.value)
            if new_dev:
                add(0.25, "recovery_from_unknown_device")
            if new_ip:
                add(0.1, "recovery_from_unknown_ip")
        elif t == EventType.SUPPORT_TICKET:
            add(0.15, "support_ticket")
            text = e.text or ""
            if CONTACT_RX.search(text):
                add(0.15, "asks_about_contact_details")
                step = int(Step.RECOVERY_ABUSE) if re.search(r"(update|change|move)", text, re.I) else int(Step.PROBE)
            if INJECTION_RX.search(text):
                add(0.45, "instruction_like_text_in_ticket")
            if new_dev:
                add(0.2, "ticket_from_unknown_device")
        elif t == EventType.NEW_PAYEE:
            add(0.2, "new_payee")
            if new_dev:
                add(0.25, "payee_added_from_unknown_device")
        elif t in (EventType.PAYMENT, EventType.TRANSFER, EventType.VAULT_ACCESS):
            if t == EventType.VAULT_ACCESS:
                add(0.3, "vault_access")
            ratio = e.amount / p.typical_amount if p.typical_amount else 1.0
            if ratio >= 5:
                add(0.4, f"amount_{ratio:.0f}x_typical")
            elif ratio >= 2.5:
                add(0.15, f"amount_{ratio:.1f}x_typical")
            if t == EventType.TRANSFER:
                add(0.15, "transfer")
            if e.payee and e.payee not in p.payees:
                add(0.15, "unknown_payee")
            if new_dev:
                add(0.3, "money_movement_from_unknown_device")
            if t == EventType.PAYMENT and e.amount < 60 and e.payee and e.payee not in p.payees:
                add(0.1, "tiny_test_payment_to_new_payee")
        s = min(1.0, s)
        ratio = locals().get("ratio", 0.0)
        return Tier0(round(s, 3), f, step, s >= ESCALATE, t in SENSITIVE, round(ratio, 2))


# Behaviour tags: a small, LLM-independent vocabulary derived from tier-0 features. Stored on every memory
# signal so learned attack patterns can be matched no matter how a model worded its rationale.
_TAG_RULES = [
    ("unknown_device", ("login_unknown_device", "fail_from_unknown_device_or_ip", "recovery_from_unknown_device",
                        "ticket_from_unknown_device", "payee_added_from_unknown_device", "money_movement_from_unknown_device")),
    ("unknown_ip", ("login_unknown_ip", "enrolled_from_unknown_ip", "recovery_from_unknown_ip")),
    ("unusual_city", ("login_unusual_city", "enrolled_from_unusual_city")),
    ("off_hours", ("login_off_hours",)),
    ("asks_contact", ("asks_about_contact_details",)),
    ("instruction_text", ("instruction_like_text_in_ticket",)),
    ("unknown_payee", ("unknown_payee",)),
    ("tiny_payment", ("tiny_test_payment_to_new_payee",)),
    ("emulator", ("emulator_detected",)),
    ("fp_change", ("device_fingerprint_changed",)),
]


def tags_from_features(features: list[str]) -> list[str]:
    fs = set(features)
    tags = {tag for tag, names in _TAG_RULES if fs & set(names)}
    for f in features:
        if f.startswith("fail_burst"):
            tags.add("fail_burst")
        elif f.startswith("success_after_"):
            tags.add("after_fails")
        elif f.startswith("amount_") and f.endswith("x_typical"):
            try:
                tags.add("large_amount" if float(f[len("amount_"):-len("x_typical")]) >= 5 else "elevated_amount")
            except ValueError:
                pass
    return sorted(tags)
