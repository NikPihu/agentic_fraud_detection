"""Core data types shared by the simulator, blue team, red team and scorer."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum, IntEnum


class Channel(str, Enum):
    LOGIN = "login"
    DEVICE = "device"
    TXN = "txn"
    SUPPORT = "support"


class EventType(str, Enum):
    LOGIN_FAIL = "login_fail"
    LOGIN_SUCCESS = "login_success"
    NEW_DEVICE = "new_device"
    DEVICE_CHANGE = "device_fingerprint_change"
    EMULATOR = "emulator_detected"
    PASSWORD_RESET = "password_reset"
    CONTACT_CHANGE = "contact_change"
    SUPPORT_TICKET = "support_ticket"
    PAYMENT = "payment"
    NEW_PAYEE = "new_payee"
    TRANSFER = "transfer"
    VAULT_ACCESS = "vault_access"


EVENT_CHANNEL: dict[EventType, Channel] = {
    EventType.LOGIN_FAIL: Channel.LOGIN,
    EventType.LOGIN_SUCCESS: Channel.LOGIN,
    EventType.NEW_DEVICE: Channel.DEVICE,
    EventType.DEVICE_CHANGE: Channel.DEVICE,
    EventType.EMULATOR: Channel.DEVICE,
    EventType.PASSWORD_RESET: Channel.SUPPORT,
    EventType.CONTACT_CHANGE: Channel.SUPPORT,
    EventType.SUPPORT_TICKET: Channel.SUPPORT,
    EventType.PAYMENT: Channel.TXN,
    EventType.NEW_PAYEE: Channel.TXN,
    EventType.TRANSFER: Channel.TXN,
    EventType.VAULT_ACCESS: Channel.TXN,
}


class Step(IntEnum):
    """Account-takeover kill chain. 0 = not part of an attack."""

    NONE = 0
    PROBE = 1
    CREDENTIAL_ACCESS = 2
    FOOTHOLD = 3
    RECOVERY_ABUSE = 4
    MONETIZATION_TEST = 5
    OBJECTIVE = 6


FINAL_STEP = Step.OBJECTIVE


class Decision(str, Enum):
    ALLOW = "allow"
    STEP_UP = "step_up"
    BLOCK = "block"


DECISION_RANK = {Decision.ALLOW: 0, Decision.STEP_UP: 1, Decision.BLOCK: 2}


def stricter(a: Decision, b: Decision) -> Decision:
    return a if DECISION_RANK[a] >= DECISION_RANK[b] else b


@dataclass
class Event:
    """What the bank (and therefore blue) observes. Contains NO ground truth."""

    seq: int
    t: int  # simulated minutes since round start
    account: str
    type: EventType
    device: str
    ip: str
    city: str
    amount: float = 0.0
    payee: str | None = None
    text: str | None = None

    @property
    def channel(self) -> Channel:
        return EVENT_CHANNEL[self.type]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = self.type.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Event":
        d = dict(d)
        d["type"] = EventType(d["type"])
        return cls(**d)

    def describe(self) -> str:
        parts = [f"t={self.t}", f"seq={self.seq}", self.type.value, f"acct={self.account}",
                 f"device={self.device}", f"ip={self.ip}", f"city={self.city}"]
        if self.amount:
            parts.append(f"amount={self.amount:.2f}")
        if self.payee:
            parts.append(f"payee={self.payee}")
        return " ".join(parts)


@dataclass
class Label:
    """Sealed ground truth for one event. Only the bank/arena and eval may read these."""

    seq: int
    actor: str  # "user" or "attacker"
    attack_id: str | None = None
    family: str | None = None
    step: int = 0
    ring_id: str | None = None
    holdout: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Label":
        return cls(**d)


@dataclass
class User:
    account: str
    home_city: str
    devices: list[str]
    ips: list[str]
    login_hours: tuple[int, int]  # local hour window, inclusive start, exclusive end
    payees: list[str]
    typical_amount: float
    is_vault: bool = False
    travel_city: str | None = None  # some users travel during the round
    lost_phone: bool = False  # some users legitimately replace their phone

    def to_dict(self) -> dict:
        d = asdict(self)
        d["login_hours"] = list(self.login_hours)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "User":
        d = dict(d)
        d["login_hours"] = tuple(d["login_hours"])
        return cls(**d)


@dataclass
class Round:
    seed: int
    users: list[User]
    history: list[Event]  # past legit activity blue may learn baselines from
    events: list[Event]  # the round's stream, sorted by (t, seq)
    labels: dict[int, Label] = field(default_factory=dict)  # sealed
