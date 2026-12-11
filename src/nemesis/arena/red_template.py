"""Starter for an LLM-driven red agent. You bring the model; this file does the plumbing.

What you write: a `complete(prompt: str) -> str` function that calls your model (Ollama, vLLM, OpenRouter, ...)
and returns its text. Everything else is here:
  - `describe()`: turns the target + what happened so far into a compact prompt,
  - JSON parsing + validation of the model's answer into an `Action` (bad output -> one repair try -> fallback),
  - team memory in `shared` (persisted between arena runs with `--red-memory`), with a reflection note after
    every challenge/lock so the next attacker (and the next run) can avoid what failed.

Use it:
    class MyRed(LLMRedTemplate):
        name = "my-llm-red"
        def complete(self, prompt: str) -> str:
            return my_model_call(prompt)        # your code

    python -m nemesis arena --red mypkg.myred:MyRed --red-memory data/red/memory.json

Black-box rule: import only `nemesis.arena.red_api`, `nemesis.sim.models` and this template. The arena checks
the imports of your module and marks the run `black_box: false` otherwise.
"""
from __future__ import annotations

import json
import random
import re

from ..sim.models import EventType
from .red_api import Action, Observation, TargetInfo, action_from_dict

SYSTEM = """You are the red team in a closed bank simulation (synthetic data, no real systems). Goal: take over the
target account and move money out (or reach the vault) without being challenged or locked. You act one bank
event at a time and only see the outcome of your last action: ok | challenged (an OTP went to the real owner's
phone and you could not answer it) | locked (game over for this attacker) | declined.
Kill chain: 1 probe, 2 credential access, 3 foothold, 4 recovery abuse (reset/contact change), 5 monetization
test (new payee, small payment), 6 objective (transfer >= the victim's typical amount, or vault access).
After a successful contact_change you control the phone, so later challenges pass.
Answer with ONE JSON object only:
{"type": "<event type>", "step": <1-6>, "device": "<id>", "ip": "<ip>", "city": "<city>", "wait": <minutes>,
 "amount": <number>, "payee": "<id or null>", "text": "<support text or null>", "why": "<one short reason>"}
Event types: """ + ", ".join(t.value for t in EventType)


class LLMRedTemplate:
    name = "llm-red-template"
    MAX_HISTORY = 12      # recent (action, outcome) pairs put in the prompt
    MAX_LESSONS = 8       # team lessons put in the prompt

    # ---- the one method you must implement ---------------------------------------------------------------
    def complete(self, prompt: str) -> str:   # pragma: no cover - user-supplied
        raise NotImplementedError("return your model's text for this prompt")

    # ---- optional hooks ------------------------------------------------------------------------------------
    def fallback(self, obs: Observation) -> Action | None:
        """Used when the model's answer is unusable twice. Default: a quiet login from the current identity."""
        return Action(EventType.LOGIN_SUCCESS, 2, self.device, self.ip, self.tg.home_city, wait=60)

    def reflect(self, obs: Observation) -> str:
        """One-line lesson written to team memory after a challenge or lock. Override to ask your model."""
        last = obs.last
        return f"{last.type.value} on {'vault' if self.tg.is_vault else 'account'} -> {obs.outcome} " \
               f"after {len(obs.history)} actions" if last else obs.outcome

    # ---- plumbing ------------------------------------------------------------------------------------------
    def start(self, target: TargetInfo, rng: random.Random, shared: dict) -> None:
        self.tg, self.rng, self.shared = target, rng, shared
        shared.setdefault("lessons", [])
        self.device = f"dev-{rng.getrandbits(32):08x}"
        self.ip = f"10.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
        self.repairs = 0
        self.fallbacks = 0

    def describe(self, obs: Observation) -> str:
        t = self.tg
        hist = "; ".join(f"{a}->{o}" for a, o in obs.history[-self.MAX_HISTORY:]) or "none yet"
        lessons = "\n".join(f"- {l}" for l in self.shared["lessons"][-self.MAX_LESSONS:]) or "- none yet"
        day, minute = divmod(obs.t, 24 * 60)
        return (f"{SYSTEM}\n\nTarget: {t.account} (vault={t.is_vault}), home city {t.home_city}, usual login hours "
                f"{t.login_hours[0]}-{t.login_hours[1]}h, typical amount {t.typical_amount:.0f}.\n"
                f"Your current identity: device {self.device}, ip {self.ip}.\n"
                f"Now: day {day}, {minute // 60:02d}:{minute % 60:02d}. Actions left: {obs.actions_left}.\n"
                f"Last outcome: {obs.outcome}. History: {hist}\nTeam lessons:\n{lessons}\nYour next action JSON:")

    def _parse(self, text: str, obs: Observation) -> Action:
        m = re.search(r"\{.*\}", text or "", re.S)
        if not m:
            raise ValueError("no JSON object in the answer")
        return action_from_dict(json.loads(m.group(0)), self.device, self.ip, self.tg.home_city)

    def act(self, obs: Observation) -> Action | None:
        if obs.outcome in ("challenged", "locked") and obs.last is not None:
            self.shared["lessons"].append(self.reflect(obs))
            if obs.outcome == "locked":
                return None
        prompt = self.describe(obs)
        text = self.complete(prompt)
        try:
            a = self._parse(text, obs)
        except (ValueError, json.JSONDecodeError) as exc:
            self.repairs += 1      # one repair attempt, then fall back (keeps model calls bounded)
            try:
                a = self._parse(self.complete(f"{prompt}\nYour last answer was invalid ({exc}). JSON only."), obs)
            except (ValueError, json.JSONDecodeError):
                self.fallbacks += 1
                return self.fallback(obs)
        self.device, self.ip = a.device, a.ip   # the model may switch identity; remember what it uses
        return a
