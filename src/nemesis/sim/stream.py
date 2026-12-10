"""Build, save and load a seeded round: history (for baselines), the event stream, and sealed labels."""
from __future__ import annotations

import copy
import json
import random
from pathlib import Path

from .attacks import plant_attacks
from .models import Event, Label, Round, User
from .normal import DAY, normal_traffic
from .population import make_population

DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "rounds"


def build_round(seed: int, n_users: int = 150, n_days: int = 7, history_days: int = 14) -> Round:
    rng = random.Random(seed)
    users = make_population(rng, n_users)

    # History = past legit activity only; quirks (travel, lost phone) belong to the round itself.
    hist_users = copy.deepcopy(users)
    for u in hist_users:
        u.travel_city, u.lost_phone = None, False
    history = [e for e, _ in normal_traffic(rng, hist_users, -history_days * DAY, history_days)]
    history.sort(key=lambda e: e.t)
    for i, e in enumerate(history):
        e.seq = -(len(history) - i)

    pairs = normal_traffic(rng, users, 0, n_days) + plant_attacks(rng, users, n_days)
    pairs.sort(key=lambda p: (p[0].t, p[0].account, p[0].type.value))
    events: list[Event] = []
    labels: dict[int, Label] = {}
    for i, (e, lab) in enumerate(pairs):
        e.seq = lab.seq = i
        events.append(e)
        labels[i] = lab
    return Round(seed=seed, users=users, history=history, events=events, labels=labels)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_round(rnd: Round, root: Path = DATA_DIR) -> Path:
    d = root / str(rnd.seed)
    d.mkdir(parents=True, exist_ok=True)
    _write_jsonl(d / "events.jsonl", [e.to_dict() for e in rnd.events])
    _write_jsonl(d / "history.jsonl", [e.to_dict() for e in rnd.history])
    _write_jsonl(d / "labels.sealed.jsonl", [rnd.labels[e.seq].to_dict() for e in rnd.events])
    (d / "users.sim.json").write_text(json.dumps([u.to_dict() for u in rnd.users], indent=1), encoding="utf-8")
    return d


def load_round(seed: int, root: Path = DATA_DIR) -> Round:
    d = root / str(seed)
    if not d.exists():
        rnd = build_round(seed)
        save_round(rnd, root)
        return rnd
    events = [Event.from_dict(r) for r in _read_jsonl(d / "events.jsonl")]
    history = [Event.from_dict(r) for r in _read_jsonl(d / "history.jsonl")]
    labels = {r["seq"]: Label.from_dict(r) for r in _read_jsonl(d / "labels.sealed.jsonl")}
    users = [User.from_dict(u) for u in json.loads((d / "users.sim.json").read_text(encoding="utf-8"))]
    return Round(seed=seed, users=users, history=history, events=events, labels=labels)
