import pytest

from nemesis.blue.pipeline import BluePipeline
from nemesis.blue.llm import FakeLLM
from nemesis.blue.rules import Baselines
from nemesis.budget import Budget, BudgetExceeded
from nemesis.config import Settings
from nemesis.memory.base import SignalRecord
from nemesis.memory.local import LocalMemory
from nemesis.runner import run_round
from nemesis.sim.models import FINAL_STEP
from nemesis.sim.stream import build_round


@pytest.fixture(scope="module")
def rnd():
    return build_round(7)


def test_round_is_deterministic(rnd):
    other = build_round(7)
    assert [e.to_dict() for e in rnd.events] == [e.to_dict() for e in other.events]
    assert 1500 <= len(rnd.events) <= 2600


def test_every_attack_is_labelled_through_its_chain(rnd):
    steps: dict[str, set[int]] = {}
    for lab in rnd.labels.values():
        if lab.actor == "attacker":
            steps.setdefault(lab.attack_id, set()).add(lab.step)
    assert len(steps) >= 20
    assert sum(1 for s in steps.values() if int(FINAL_STEP) in s) >= len(steps) // 3  # ring decoys stop early
    assert all(lab.seq == e.seq for e, lab in ((e, rnd.labels[e.seq]) for e in rnd.events))


def test_normal_traffic_rarely_escalates(rnd):
    base = Baselines(rnd.history)
    legit = [e for e in rnd.events if rnd.labels[e.seq].actor == "user"]
    rate = sum(base.score(e).escalate for e in legit) / len(legit)
    assert rate < 0.15, rate


def test_rules_fire_on_attacks(rnd):
    base = Baselines(rnd.history)
    attacks = [e for e in rnd.events if rnd.labels[e.seq].actor == "attacker"]
    assert sum(base.score(e).escalate for e in attacks) / len(attacks) > 0.5


def test_signal_text_roundtrip():
    s = SignalRecord("login-agent", "acct-001", "dev-1", "10.0.0.1", "login", "login_success", 0.62,
                     "login_unknown_device", 2, 120, 5, "new device; odd hour", "r1")
    back = SignalRecord.from_text(s.to_text(), "r1")
    assert back.account == "acct-001" and back.severity == 0.62 and back.step_hint == 2 and back.seq == 5


def test_private_memory_hides_other_agents():
    b = Budget()
    mem = LocalMemory(b, "r", shared=False)
    mem.add_signal(SignalRecord("device-agent", "a", "d", "i", "device", "new_device", 0.5, "x", 3, 1, 1, "", "r"))
    assert mem.search_signals("login-agent", account="a") == []
    assert len(mem.search_signals("device-agent", account="a")) == 1


def test_budget_cap_stops_cleanly(rnd):
    res = run_round(rnd, memory_kind="local", llm_provider="fake", settings=Settings(), limit=None,
                    budget=Budget(max_meko_calls=20), save=False)
    assert res["stopped_early"] and res["budget"]["memory_calls_total"] == 20


def test_shared_memory_beats_private(rnd):
    def run(kind):
        return run_round(rnd, memory_kind=kind, llm_provider="fake", settings=Settings(), limit=None,
                         budget=Budget(10**9, 10**9), save=False)["metrics"]
    shared, private = run("local"), run("local-private")
    assert shared["overall"]["caught_before_takeover"] > private["overall"]["caught_before_takeover"]
    assert shared["overall"]["takeovers"] <= private["overall"]["takeovers"]
    assert not shared["vault_breached"]
    assert shared["legit"]["accounts_wrongly_locked"] <= 5


def test_pipeline_traces_have_evidence(rnd):
    mem = LocalMemory(Budget(10**9, 10**9), "r")
    blue = BluePipeline(rnd.history, mem, FakeLLM(), "m", "m")
    for e in rnd.events[:800]:
        blue.handle(e)
    assert blue.traces and all({"decision", "risk", "evidence", "rationale"} <= t.keys() for t in blue.traces)


def test_lenient_llm_cannot_be_trust_poisoned(rnd):
    """Worst case a real LLM is allowed (every severity at the guardrail floor): quiet use must not make an
    attacker's device trusted, and large transfers after a contact change must not go through."""
    res = run_round(rnd, memory_kind="local", llm_provider="fake", settings=Settings(), limit=None,
                    budget=Budget(10**9, 10**9), save=False, fake_damp=1.0)
    fam = res["metrics"]["by_family"]
    assert res["metrics"]["overall"]["takeovers"] == 0
    assert fam["mimicry"]["takeovers"] == 0 and fam["trust_poisoning"]["takeovers"] == 0
    assert not res["metrics"]["vault_breached"]


def test_shared_memory_stops_attacks_earlier_than_private(rnd):
    def early(kind):
        return run_round(rnd, memory_kind=kind, llm_provider="fake", settings=Settings(), limit=None,
                         budget=Budget(10**9, 10**9), save=False, fake_damp=1.0)["metrics"]["overall"]["mean_steps_early"]
    assert early("local") > early("local-private") + 0.5
