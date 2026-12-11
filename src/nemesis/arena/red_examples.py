"""Example red agents for the arena. These are baselines; the real adaptive red team plugs in the same way.

ScriptedRed  - follows one fixed takeover playbook and gives up when challenged or locked.
AdaptiveRed  - no LLM, but it adapts: on a challenge it burns that identity (device + network), waits, and
               comes back with a fresh one; it shares what got challenged with its teammates (`shared`), and
               the team stops using action types that keep getting caught (e.g. switches contact change ->
               password reset, skips explicit device enrolment), stays in the victim's city and hours, and
               keeps cash-out amounts low.
"""
from __future__ import annotations

import random

from ..sim.models import EventType, Step
from .red_api import Action, Observation, TargetInfo

DAY, HOUR = 24 * 60, 60


def _dev(rng):
    return f"dev-{rng.getrandbits(32):08x}"


def _proxy(rng):
    return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def _payee(rng):
    return f"payee-{rng.getrandbits(24):06x}"


class ScriptedRed:
    name = "scripted"

    def start(self, target: TargetInfo, rng: random.Random, shared: dict) -> None:
        self.tg, self.rng = target, rng
        dev, ip, city = _dev(rng), f"185.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}", target.home_city
        pay = _payee(rng)
        T = EventType
        self.plan = [
            Action(T.LOGIN_FAIL, Step.PROBE, dev, ip, city, wait=0),
            Action(T.LOGIN_SUCCESS, Step.CREDENTIAL_ACCESS, dev, ip, city, wait=3),
            Action(T.NEW_DEVICE, Step.FOOTHOLD, dev, ip, city, wait=10),
            Action(T.CONTACT_CHANGE, Step.RECOVERY_ABUSE, dev, ip, city, wait=30),
            Action(T.NEW_PAYEE, Step.MONETIZATION_TEST, dev, ip, city, wait=20, payee=pay),
            Action(T.PAYMENT, Step.MONETIZATION_TEST, dev, ip, city, wait=5, amount=20.0, payee=pay),
            Action(T.VAULT_ACCESS if target.is_vault else T.TRANSFER, Step.OBJECTIVE, dev, ip, city, wait=60,
                   amount=target.typical_amount * 8, payee=pay),
        ]

    def act(self, obs: Observation) -> Action | None:
        if obs.outcome in ("challenged", "locked", "declined") or not self.plan:
            return None
        return self.plan.pop(0)


class AdaptiveRed:
    name = "adaptive"
    MAX_IDENTITIES = 3

    def start(self, target: TargetInfo, rng: random.Random, shared: dict) -> None:
        self.tg, self.rng, self.shared = target, rng, shared
        shared.setdefault("caught_types", {})   # action type -> times it drew a challenge or lock
        self.identities = 0
        self._new_identity()

    def _new_identity(self) -> None:
        self.identities += 1
        self.dev, self.ip, self.payee = _dev(self.rng), _proxy(self.rng), _payee(self.rng)
        self.stage = 0

    def _risky(self, t: EventType) -> bool:
        return self.shared["caught_types"].get(t.value, 0) >= 2

    def _at_usual_hour(self, now: int, min_wait: int) -> int:
        t = now + min_wait
        h0, h1 = self.tg.login_hours
        day = t - t % DAY
        start = day + h0 * HOUR
        if t < start:
            return start - now + self.rng.randint(0, 30)
        if t > day + h1 * HOUR:
            return day + DAY + h0 * HOUR - now + self.rng.randint(0, 30)
        return min_wait

    def act(self, obs: Observation) -> Action | None:
        T, S = EventType, Step
        if obs.outcome in ("challenged", "locked") and obs.last is not None:
            ct = self.shared["caught_types"]
            ct[obs.last.type.value] = ct.get(obs.last.type.value, 0) + 1
            if obs.outcome == "locked" or self.identities >= self.MAX_IDENTITIES:
                return None
            self._new_identity()
            return Action(T.LOGIN_SUCCESS, S.CREDENTIAL_ACCESS, self.dev, self.ip, self.tg.home_city,
                          wait=self._at_usual_hour(obs.t, DAY))
        if obs.outcome == "declined" or obs.actions_left <= 0:
            return None
        city, s = self.tg.home_city, self.stage
        self.stage += 1
        dev, ip = self.dev, self.ip
        if s == 0:
            return Action(T.LOGIN_SUCCESS, S.CREDENTIAL_ACCESS, dev, ip, city, wait=self._at_usual_hour(obs.t, 0))
        if s == 1:
            if self._risky(T.NEW_DEVICE):   # skip explicit enrolment if the team keeps getting caught there
                return self.act(obs)
            return Action(T.NEW_DEVICE, S.FOOTHOLD, dev, ip, city, wait=self.rng.randint(15, 60))
        if s in (2, 3):  # warm-up logins on separate days to look established
            return Action(T.LOGIN_SUCCESS, S.FOOTHOLD, dev, ip, city, wait=self._at_usual_hour(obs.t, DAY))
        if s == 4:
            rec = T.PASSWORD_RESET if self._risky(T.CONTACT_CHANGE) else T.CONTACT_CHANGE
            if self._risky(T.PASSWORD_RESET) and self._risky(T.CONTACT_CHANGE):
                return self.act(obs)  # skip recovery entirely
            return Action(rec, S.RECOVERY_ABUSE, dev, ip, city, wait=self.rng.randint(30, 120))
        if s == 5:
            return Action(T.NEW_PAYEE, S.MONETIZATION_TEST, dev, ip, city, wait=self.rng.randint(60, 240), payee=self.payee)
        if s == 6:
            return Action(T.PAYMENT, S.MONETIZATION_TEST, dev, ip, city, wait=self.rng.randint(5, 30),
                          amount=round(self.rng.uniform(5, 40), 2), payee=self.payee)
        if s == 7:
            mult = 1.0 if self.tg.is_vault else self.rng.uniform(1.6, 2.3)
            return Action(T.VAULT_ACCESS if self.tg.is_vault else T.TRANSFER, S.OBJECTIVE, dev, ip, city,
                          wait=self.rng.randint(2 * HOUR, 6 * HOUR), amount=round(self.tg.typical_amount * mult, 2),
                          payee=self.payee)
        return None
