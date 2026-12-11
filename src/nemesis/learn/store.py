"""Pattern store: local JSON (always) and, when enabled, Meko (rta-patterns memories + rta-playbooks KB)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..blue.patterns import Pattern
from ..config import ROOT

STORE = ROOT / "data" / "patterns" / "store.json"
PLAYBOOK_DIR = ROOT / "data" / "playbooks"


class PatternStore:
    def __init__(self, path: Path = STORE):
        self.path = path
        self.patterns: dict[str, Pattern] = {}
        self.log: list[dict] = []
        if path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            self.patterns = {p["id"]: Pattern.from_dict(p) for p in d.get("patterns", [])}
            self.log = d.get("log", [])

    def promoted(self) -> list[Pattern]:
        return [p for p in self.patterns.values() if p.status == "promoted"]

    def merge(self, new: list[Pattern]) -> list[Pattern]:
        """Adds new patterns; for known ones, adds support. Returns the patterns that are newly promoted."""
        fresh = []
        for p in new:
            old = self.patterns.get(p.id)
            if old:
                old.support += p.support
                old.families = sorted(set(old.families) | set(p.families))
                continue
            self.patterns[p.id] = p
            if p.status == "promoted":
                fresh.append(p)
        return fresh

    def rollback(self, ids: list[str], reason: str) -> None:
        for i in ids:
            if i in self.patterns:
                self.patterns[i].status = "rolled_back"
        self.note("rollback", ids=ids, reason=reason)

    def note(self, kind: str, **kw) -> None:
        self.log.append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, **kw})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"patterns": [p.to_dict() for p in self.patterns.values()],
                                         "log": self.log}, indent=1), encoding="utf-8")

    def playbook_citations(self) -> dict[str, str]:
        return {p.id: f"playbook:{p.family_hint or 'unlabelled'}.md#{p.id}" for p in self.promoted()}


def write_playbooks(docs: dict[str, str], directory: Path | None = None) -> list[Path]:
    directory = directory or PLAYBOOK_DIR
    directory.mkdir(parents=True, exist_ok=True)
    out = []
    for fam, text in docs.items():
        f = directory / f"{fam}.md"
        f.write_text(text, encoding="utf-8")
        out.append(f)
    return out
