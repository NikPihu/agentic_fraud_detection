"""Legitimate customer behaviour, including the awkward-but-innocent cases that cause false positives
(typos, travel, a lost phone, an occasional big transfer)."""
from __future__ import annotations

import random
import zlib

from .models import Event, EventType, Label, User
from .population import _device, _ip

DAY = 24 * 60

LEGIT_TICKETS = [
    "Hi, the app keeps logging me out, can you check?",
    "How do I download last month's statement?",
    "My card was declined at a shop yesterday, why?",
    "Please increase my daily transfer limit for a house deposit.",
    "Is there a fee for international transfers?",
]


def _ev(t: int, user: User, etype: EventType, device: str, ip: str, city: str, **kw) -> tuple[Event, Label]:
    return Event(seq=-1, t=t, account=user.account, type=etype, device=device, ip=ip, city=city, **kw), Label(seq=-1, actor="user")


def user_day(rng: random.Random, user: User, day: int, day_start: int, n_days: int) -> list[tuple[Event, Label]]:
    out: list[tuple[Event, Label]] = []
    travelling = user.travel_city is not None and n_days >= 5 and 2 <= day <= 4
    city = user.travel_city if travelling else user.home_city
    hotel_ip = _ip(random.Random(zlib.crc32(f"{user.account}:hotel".encode())))

    # Lost-phone users replace their phone on day 1 (legit recovery flow: ticket -> contact change -> new device).
    if user.lost_phone and day == 1:
        new_dev = _device(random.Random(zlib.crc32(f"{user.account}:newphone".encode())))
        t = day_start + 10 * 60 + rng.randint(0, 120)
        out.append(_ev(t, user, EventType.SUPPORT_TICKET, user.devices[0], user.ips[0], user.home_city,
                       text="I lost my phone yesterday, please help me move my account to my new number."))
        out.append(_ev(t + 25, user, EventType.CONTACT_CHANGE, user.devices[0], user.ips[0], user.home_city))
        out.append(_ev(t + 40, user, EventType.NEW_DEVICE, new_dev, user.ips[0], user.home_city))
        user.devices.append(new_dev)

    sessions = rng.choices([0, 1, 1, 2], k=1)[0]
    if user.is_vault:
        sessions = 1 if day % 7 < 5 else 0
    for _ in range(sessions):
        h0, h1 = user.login_hours
        t = day_start + rng.randint(h0 * 60, max(h0 * 60, h1 * 60 - 1))
        device = user.devices[-1] if rng.random() < 0.7 else rng.choice(user.devices)
        ip = hotel_ip if travelling else rng.choice(user.ips)
        if rng.random() < 0.08:  # typo
            out.append(_ev(t, user, EventType.LOGIN_FAIL, device, ip, city))
            t += rng.randint(1, 3)
        out.append(_ev(t, user, EventType.LOGIN_SUCCESS, device, ip, city))
        t += rng.randint(2, 20)
        if user.is_vault:
            out.append(_ev(t, user, EventType.VAULT_ACCESS, device, ip, city, amount=round(user.typical_amount * rng.uniform(0.5, 1.2), 2)))
            continue
        r = rng.random()
        if r < 0.40:
            out.append(_ev(t, user, EventType.PAYMENT, device, ip, city,
                           amount=round(user.typical_amount * rng.lognormvariate(0, 0.4), 2), payee=rng.choice(user.payees)))
        elif r < 0.45:
            p = f"payee-{rng.getrandbits(24):06x}"
            out.append(_ev(t, user, EventType.NEW_PAYEE, device, ip, city, payee=p))
            out.append(_ev(t + rng.randint(1, 10), user, EventType.PAYMENT, device, ip, city,
                           amount=round(user.typical_amount * rng.lognormvariate(0, 0.4), 2), payee=p))
            user.payees.append(p)
        elif r < 0.47:
            out.append(_ev(t, user, EventType.TRANSFER, device, ip, city,
                           amount=round(user.typical_amount * rng.uniform(2, 4), 2), payee=rng.choice(user.payees)))
    if rng.random() < 0.01:
        t = day_start + rng.randint(user.login_hours[0] * 60, user.login_hours[1] * 60 - 1)
        out.append(_ev(t, user, EventType.PASSWORD_RESET, user.devices[0], user.ips[0], user.home_city))
    if rng.random() < 0.015:
        t = day_start + rng.randint(9 * 60, 20 * 60)
        out.append(_ev(t, user, EventType.SUPPORT_TICKET, user.devices[0], user.ips[0], user.home_city,
                       text=rng.choice(LEGIT_TICKETS)))
    return out


def normal_traffic(rng: random.Random, users: list[User], start: int, n_days: int) -> list[tuple[Event, Label]]:
    out: list[tuple[Event, Label]] = []
    for day in range(n_days):
        for user in users:
            out.extend(user_day(rng, user, day, start + day * DAY, n_days))
    return out
