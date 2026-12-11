"""Learned attack patterns: "Remember the Attacker".

A pattern is the *early* part of a confirmed attack, written as ordered tokens (event type + behaviour tags),
plus the step the attacker took next. If an account's memory shows the same prefix again, blue knows what is
coming and can step up before it happens. Tokens use tier-0 tags, so matching does not depend on LLM wording.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field

from ..memory.base import SignalRecord
from ..sim.models import EventType
from .rules import STEP_HINT

MATCH_WINDOW = 72 * 60  # a prefix must appear within this many sim minutes
MIN_PREFIX = 2          # at least this many tokens must match before a pattern fires


@dataclass(frozen=True)
class Token:
    event: str
    tags: frozenset[str] = frozenset()

    def matches(self, event: str, tags: frozenset[str]) -> bool:
        return self.event == event and self.tags <= tags

    def __str__(self) -> str:
        return f"{self.event}[{','.join(sorted(self.tags))}]" if self.tags else self.event

    @classmethod
    def parse(cls, s: str) -> "Token":
        if "[" in s:
            ev, rest = s.split("[", 1)
            return cls(ev, frozenset(t for t in rest.rstrip("]").split(",") if t))
        return cls(s)


@dataclass
class Pattern:
    prefix: list[str]           # token strings, in order
    next: str                   # token string the attacker did next
    family_hint: str = ""       # analyst label from the confirmed case (informational only)
    support: int = 1            # confirmed attacks that showed this prefix
    legit_matches: int = 0      # legit accounts the prefix also matched during the gate check
    status: str = "candidate"   # candidate | promoted | rejected | rolled_back
    source_run: str = ""
    families: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return "pat-" + hashlib.sha1((" > ".join(self.prefix) + " => " + self.next).encode()).hexdigest()[:8]

    @property
    def next_step(self) -> int:
        ev = Token.parse(self.next).event
        try:
            return int(STEP_HINT[EventType(ev)])
        except ValueError:
            return 0

    def tokens(self) -> list[Token]:
        return [Token.parse(p) for p in self.prefix]

    def to_text(self) -> str:
        return (f"PATTERN {self.id} status={self.status} family_hint={self.family_hint or '-'} support={self.support} "
                f"legit_matches={self.legit_matches} prefix={' > '.join(self.prefix)} next={self.next} "
                f"next_step={self.next_step} :: when an account shows this sequence, the attacker's next move was "
                f"{self.next}; step up before it")

    def to_dict(self) -> dict:
        return {**asdict(self), "id": self.id}

    @classmethod
    def from_dict(cls, d: dict) -> "Pattern":
        d = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**d)


@dataclass
class PatternHit:
    pattern: Pattern
    matched: int                # how many prefix tokens matched
    evidence_ids: list[str]

    def describe(self) -> str:
        return (f"{self.pattern.id} ({self.pattern.family_hint or 'learned'}): matched {self.matched}/"
                f"{len(self.pattern.prefix)} of {' > '.join(self.pattern.prefix)}; next expected {self.pattern.next}")


def match_sequence(tokens: list[Token], seq: list[tuple[int, str, frozenset[str], str | None]],
                   window: int = MATCH_WINDOW) -> tuple[int, list[str]]:
    """Greedy in-order subsequence match. `seq` items: (t, event, tags, memory id), time-ordered; the LAST item
    must be part of the match (the pattern fires on the current event). Returns (#tokens matched, ids)."""
    if not seq or not tokens:
        return 0, []
    best = (0, [])
    last_t = seq[-1][0]
    # try ending the match at each prefix token position k, with the current event matching token k
    for k in range(len(tokens) - 1, -1, -1):
        if not tokens[k].matches(seq[-1][1], seq[-1][2]):
            continue
        ids = [seq[-1][3]]
        j = k - 1
        for item in reversed(seq[:-1]):
            if j < 0 or last_t - item[0] > window:
                break
            if tokens[j].matches(item[1], item[2]):
                ids.append(item[3])
                j -= 1
        n = k - j
        if n > best[0] and j < 0:  # require the match to start at the first prefix token
            best = (n, [i for i in reversed(ids) if i])
    return best


def find_hits(patterns: list[Pattern], signals: list[SignalRecord], account: str) -> list[PatternHit]:
    own = sorted((s for s in signals if s.account == account and s.signal_type != "step_up_passed"),
                 key=lambda s: (s.t, s.seq))
    seq = [(s.t, s.event_type, s.tag_set(), s.id) for s in own]
    hits = []
    for p in patterns:
        if p.status != "promoted":
            continue
        n, ids = match_sequence(p.tokens(), seq)
        if n >= MIN_PREFIX:
            hits.append(PatternHit(p, n, ids))
    hits.sort(key=lambda h: (-h.matched, -h.pattern.support))
    return hits


def dump(patterns: list[Pattern]) -> str:
    return json.dumps([p.to_dict() for p in patterns], indent=2)


_PAT_RX = None


def pattern_from_text(text: str) -> Pattern | None:
    """Parse Pattern.to_text() back (used when loading patterns from Meko)."""
    import re
    global _PAT_RX
    if _PAT_RX is None:
        _PAT_RX = re.compile(r"PATTERN (?P<id>pat-\w+) status=(?P<status>\w+) family_hint=(?P<fam>\S+) "
                             r"support=(?P<support>\d+) legit_matches=(?P<legit>\d+) prefix=(?P<prefix>.+?) "
                             r"next=(?P<next>\S+) next_step=\d+")
    m = _PAT_RX.search(text or "")
    if not m:
        return None
    fam = "" if m["fam"] == "-" else m["fam"]
    return Pattern(prefix=m["prefix"].split(" > "), next=m["next"], family_hint=fam, support=int(m["support"]),
                   legit_matches=int(m["legit"]), status="promoted", families=[fam] if fam else [])
