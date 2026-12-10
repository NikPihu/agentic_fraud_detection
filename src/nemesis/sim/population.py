"""Seeded synthetic customers."""
from __future__ import annotations

import random

from .models import User

CITIES = [
    "Pune", "Delhi", "Mumbai", "Bengaluru", "Chennai", "Hyderabad", "Kolkata", "Jaipur",
    "Lucknow", "Ahmedabad", "Kochi", "Indore", "Bhopal", "Nagpur", "Surat", "Chandigarh",
]
VAULT_ACCOUNT = "acct-vault"


def _device(rng: random.Random) -> str:
    return f"dev-{rng.getrandbits(32):08x}"


def _ip(rng: random.Random) -> str:
    return f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def _payee(rng: random.Random) -> str:
    return f"payee-{rng.getrandbits(24):06x}"


def make_population(rng: random.Random, n_users: int = 150) -> list[User]:
    users: list[User] = []
    for i in range(n_users):
        home = rng.choice(CITIES)
        start = rng.choice([6, 7, 8, 9, 10, 18, 19])
        users.append(
            User(
                account=f"acct-{i:03d}",
                home_city=home,
                devices=[_device(rng) for _ in range(rng.choice([1, 1, 2]))],
                ips=[_ip(rng) for _ in range(rng.choice([1, 2, 2, 3]))],
                login_hours=(start, min(start + rng.choice([4, 6, 10]), 24)),
                payees=[_payee(rng) for _ in range(rng.randint(2, 6))],
                typical_amount=round(rng.lognormvariate(7.0, 0.8), 2),  # ~ INR 1k median
                travel_city=rng.choice([c for c in CITIES if c != home]) if rng.random() < 0.08 else None,
                lost_phone=rng.random() < 0.04,
            )
        )
    users.append(
        User(
            account=VAULT_ACCOUNT,
            home_city="Mumbai",
            devices=[_device(rng)],
            ips=[_ip(rng)],
            login_hours=(9, 18),
            payees=[_payee(rng) for _ in range(3)],
            typical_amount=250_000.0,
            is_vault=True,
        )
    )
    return users


# Attacker infrastructure lives outside the customer address space.
def attacker_device(rng: random.Random) -> str:
    return f"dev-{rng.getrandbits(32):08x}"


def attacker_ip(rng: random.Random) -> str:
    return f"185.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"


def new_payee(rng: random.Random) -> str:
    return _payee(rng)
