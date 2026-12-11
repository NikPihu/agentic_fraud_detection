"""Arena rules (what the red team can and cannot do), the red starter template, co-evolution, and regression
tests for the three blue holes the arena found. All offline: rules stand in for the LLM, local memory."""
import json
import sys
import textwrap

import pytest

from nemesis.arena import coevolve as coevo_mod
from nemesis.arena.online import black_box_check, load_red, run_arena
from nemesis.arena.red_api import Action, Observation, TargetInfo, action_from_dict, referee_step
from nemesis.arena.red_template import LLMRedTemplate
from nemesis.blue.llm import FakeLLM
from nemesis.blue.pipeline import BluePipeline
from nemesis.budget import Budget
from nemesis.config import Settings
from nemesis.memory.local import LocalMemory
from nemesis.sim.bank import Bank
from nemesis.sim.models import Decision, Event, EventType, Label, Step
from nemesis.sim.stream import build_base

DAY = 24 * 60
TGT = TargetInfo("acct-1", "Pune", (8, 22), 1000.0, False)
VAULT = TargetInfo("acct-vault", "Pune", (8, 22), 1000.0, True)


def _arena(red, **kw):
    kw.setdefault("seed", 7)
    return run_arena(red=red, memory_kind="local", llm_provider="fake", settings=Settings(),
                     budget=Budget(10**9, 10**9), save=False, **kw)


# ---- rules of engagement -------------------------------------------------------------------------------------
def test_referee_assigns_the_scored_step_not_red():
    a = lambda t, **k: Action(t, Step.OBJECTIVE, "d", "i", "Pune", **k)   # red claims "objective" every time
    assert referee_step(a(EventType.LOGIN_SUCCESS), TGT, False) == Step.CREDENTIAL_ACCESS
    assert referee_step(a(EventType.LOGIN_SUCCESS), TGT, True) == Step.FOOTHOLD
    assert referee_step(a(EventType.TRANSFER, amount=50), TGT, True) == Step.MONETIZATION_TEST
    assert referee_step(a(EventType.TRANSFER, amount=1000), TGT, True) == Step.OBJECTIVE
    assert referee_step(a(EventType.VAULT_ACCESS, amount=5), TGT, True) == Step.MONETIZATION_TEST   # not the vault
    assert referee_step(a(EventType.VAULT_ACCESS, amount=5), VAULT, True) == Step.OBJECTIVE


class LyingRed:
    """Only logs in, but labels every action 'objective' to fake a breach."""
    name = "liar"

    def start(self, target, rng, shared):
        self.tg = target

    def act(self, obs):
        return Action(EventType.LOGIN_SUCCESS, Step.OBJECTIVE, "dev-same", "10.0.0.1", self.tg.home_city, wait=60)


def test_red_cannot_fake_a_breach_by_mislabelling():
    sys.modules[__name__].LyingRed = LyingRed
    res = _arena(f"{__name__}:LyingRed", n_attackers=3, action_budget=5)
    assert res["breaches"] == 0 and not res["vault_breached"]
    assert all(p["intent_mismatches"] > 0 for p in res["attackers"].values())


def test_failed_challenge_allows_retry_but_lock_ends_attacker():
    bank = Bank({}, [], retry=True)
    ev = lambda s, t=EventType.LOGIN_SUCCESS: Event(s, s, "acct-1", t, "d", "i", "c")
    lab = lambda s, step: Label(s, "attacker", "red-00", "arena_x", step=step)
    for s, step, d in ((0, 2, Decision.STEP_UP), (1, 2, Decision.ALLOW)):
        e, l = ev(s), lab(s, step)
        bank.register(e, l)
        assert bank.is_live(e)
        bank.apply(e, d)
    st = bank.attacks["red-00"]
    assert st.challenges == 1 and st.stopped_at == 2 and st.reached == 2   # first stop kept, retry got through
    e, l = ev(2), lab(2, 3)
    bank.register(e, l)
    assert bank.apply(e, Decision.BLOCK) == "locked"
    e, l = ev(3), lab(3, 3)
    bank.register(e, l)
    assert bank.pre_declined(e)   # locked account: everything after is declined


def test_black_box_check_flags_imports_of_blue_internals(tmp_path, monkeypatch):
    (tmp_path / "clean_red.py").write_text(textwrap.dedent("""
        from nemesis.arena.red_api import Action
        from nemesis.sim.models import EventType
        class R:
            name = "clean"
    """))
    (tmp_path / "peeking_red.py").write_text(textwrap.dedent("""
        from nemesis.arena.red_api import Action
        from nemesis.blue.agents.coordinator import Coordinator
        import nemesis.memory.local
        class R:
            name = "peek"
    """))
    monkeypatch.syspath_prepend(str(tmp_path))
    assert black_box_check(load_red("clean_red:R")) == []
    assert black_box_check(load_red("peeking_red:R")) == ["nemesis.blue.agents.coordinator", "nemesis.memory.local"]


def test_red_memory_persists_between_runs(tmp_path):
    mem = tmp_path / "red.json"
    _arena("adaptive", n_attackers=3, action_budget=15, red_memory=mem)
    first = json.loads(mem.read_text())
    assert "caught_types" in first
    _arena("adaptive", n_attackers=3, action_budget=15, red_memory=mem, seed=8)
    second = json.loads(mem.read_text())
    assert sum(second["caught_types"].values()) >= sum(first["caught_types"].values())


# ---- red starter template --------------------------------------------------------------------------------------
def test_action_from_dict_validates_llm_output():
    a = action_from_dict({"type": "Transfer", "step": "objective", "amount": 50, "payee": "p1"}, "d", "i", "Pune")
    assert a.type == EventType.TRANSFER and a.step == Step.OBJECTIVE and a.device == "d" and a.city == "Pune"
    for bad in ({"type": "hack_the_bank"}, {"type": "payment", "amount": -5}, {"type": "payment", "step": 9}, "x"):
        with pytest.raises(ValueError):
            action_from_dict(bad, "d", "i", "c")


class _ScriptedModel(LLMRedTemplate):
    name = "scripted-model"
    answers: list[str] = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else "not json"


def test_llm_template_parses_repairs_and_falls_back():
    import random
    r = _ScriptedModel()
    r.prompts = []
    r.start(TGT, random.Random(1), {})
    r.answers = ['sure! {"type": "login_success", "step": 2, "wait": 30, "why": "blend in"}']
    a = r.act(Observation(0, "start", None, 10))
    assert a.type == EventType.LOGIN_SUCCESS and a.wait == 30 and r.repairs == 0
    assert "Pune" in r.prompts[0] and "Team lessons" in r.prompts[0]
    r.answers = ["garbage", '{"type": "new_payee", "payee": "p9"}']          # one repair, then valid
    assert r.act(Observation(30, "ok", a, 9)).type == EventType.NEW_PAYEE and r.repairs == 1
    r.answers = ["garbage", "still garbage"]                                  # repair fails -> fallback
    assert r.act(Observation(60, "challenged", a, 8)) is not None and r.fallbacks == 1
    assert r.shared["lessons"]                                                # the challenge left a lesson


# ---- co-evolution ------------------------------------------------------------------------------------------------
def test_coevolution_runs_and_blue_learns_from_arena_fights(tmp_path, monkeypatch):
    monkeypatch.setattr(coevo_mod, "COEVO_DIR", tmp_path)
    res = coevo_mod.coevolve(tag="t", red="adaptive", rounds=2, base_seed=101, start_from_vetted=False, replay=[],
                             n_attackers=4, action_budget=25)
    r0, r1 = res["rounds"]
    assert r0["blue_patterns"] == 0 and r0["blue_promoted"] > 0       # blue learned from the fight
    assert r1["blue_patterns"] == r0["blue_promoted"]                  # and used it next round
    assert (tmp_path / "t" / "red_memory.json").exists() and (tmp_path / "t" / "summary.md").exists()
    assert (tmp_path / "t" / "playbooks").is_dir()                     # never the vetted data/playbooks


# ---- regression tests for the holes the arena found -----------------------------------------------------------
def _blue(seed=7, damp=0.0):
    users, history, _, _ = build_base(seed)
    return users, BluePipeline(history, LocalMemory(Budget(10**9, 10**9), "t"), FakeLLM(damp), "m", "m")


def test_quiet_proxy_logins_do_not_earn_device_trust():
    users, blue = _blue(damp=1.0)   # lenient model: each login alone looks harmless (the arena breach setting)
    u = next(x for x in users if not x.is_vault)
    h = u.login_hours[0]
    for day in range(4):
        blue.handle(Event(day, day * DAY + h * 60 + 30, u.account, EventType.LOGIN_SUCCESS, "dev-red",
                          "10.9.9.9", u.home_city))
    assert "dev-red" not in blue.baselines.p[u.account].devices


def test_vault_access_is_never_allowed_by_tier0_alone():
    users, blue = _blue()
    v = next(x for x in users if x.is_vault)
    prof = blue.baselines.p[v.account]
    dev, ip = next(iter(prof.devices)), next(iter(prof.ips))
    d = blue.handle(Event(1, v.login_hours[0] * 60 + 30, v.account, EventType.VAULT_ACCESS, dev, ip, v.home_city,
                          amount=v.typical_amount))
    assert d == Decision.STEP_UP


def test_adaptive_red_with_team_memory_does_not_breach_unlearned_blue(tmp_path):
    # the case that used to breach 6/6 accounts including the vault (round 2, after red learned in round 1),
    # and wrongly lock a lost-phone customer
    for seed in (101, 102):
        res = _arena("adaptive", seed=seed, fake_damp=1.0, red_memory=tmp_path / "red.json")
        assert res["breaches"] == 0 and not res["vault_breached"]
        assert res["metrics"]["legit"]["accounts_wrongly_locked"] == 0
