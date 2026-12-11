"""Tests for the second wave: stealth suite, tags, verifier, ring-hunter, patterns + learning loop, rules-only
baseline, decision log, online arena, dashboard. All offline (rules stand in for the LLM, local memory)."""
from pathlib import Path

import pytest

from nemesis.arena.online import run_arena
from nemesis.blue.patterns import Pattern, Token, match_sequence
from nemesis.blue.pipeline import BlueConfig
from nemesis.blue.rules import Baselines
from nemesis.budget import Budget
from nemesis.config import Settings
from nemesis.eval.dashboard import write_dashboard
from nemesis.learn.loop import learn
from nemesis.learn.postmortem import gate
from nemesis.learn.store import PatternStore
from nemesis.memory.base import SignalRecord
from nemesis.runner import run_round
from nemesis.sim.stream import build_round, load_round


def _run(rnd, mem="local", cfg=None, damp=0.0, save=False, run_id=None):
    return run_round(rnd, memory_kind=mem, llm_provider="fake", settings=Settings(), limit=None,
                     budget=Budget(10**9, 10**9), save=save, fake_damp=damp, config=cfg or BlueConfig(), run_id=run_id)


@pytest.fixture(scope="module")
def stealth7():
    return load_round(7, suite="stealth")


def test_stealth_suite_is_deterministic_and_rule_aware(stealth7):
    again = build_round(7, suite="stealth")
    assert [e.to_dict() for e in again.events] == [e.to_dict() for e in stealth7.events]
    base = Baselines(stealth7.history)
    for e in stealth7.events:
        lab = stealth7.labels[e.seq]
        if lab.actor == "attacker" and lab.step <= 3:   # everything before recovery stays under single-event rules
            assert base.score(e).score < 0.6, (lab.family, e.type)


def test_signal_tags_survive_text_roundtrip():
    s = SignalRecord("login-agent", "a", "d", "i", "login", "login_success", 0.4, "x", 2, 1, 1, "r", "run",
                     tags="unknown_device,unknown_ip")
    back = SignalRecord.from_text(s.to_text())
    assert back.tag_set() == {"unknown_device", "unknown_ip"}
    old_format = s.to_text().replace(" tags=unknown_device,unknown_ip", "")
    assert SignalRecord.from_text(old_format).tags == ""


def test_pattern_matcher_needs_ordered_prefix_ending_now():
    toks = [Token("login_success", frozenset({"unknown_device"})), Token("new_payee", frozenset({"unknown_device"}))]
    ok = [(0, "login_success", frozenset({"unknown_device", "unknown_ip"}), "m1"),
          (50, "payment", frozenset(), "m2"),
          (90, "new_payee", frozenset({"unknown_device"}), "m3")]
    assert match_sequence(toks, ok) == (2, ["m1", "m3"])
    wrong_order = [ok[2], ok[0]]
    assert match_sequence(toks, wrong_order)[0] < 2
    too_old = [(0, *ok[0][1:]), (80 * 60 * 24, *ok[2][1:])]
    assert match_sequence(toks, too_old)[0] < 2


def test_gate_rejects_patterns_that_match_legit_customers(tmp_path, stealth7):
    res = _run(stealth7, save=True, run_id="pytest-gate-s7")
    d = Path(res["out_dir"])
    generic = Pattern(["login_success", "payment"], "transfer", family_hint="too_generic")
    specific = Pattern(["support_ticket[asks_contact,unknown_device]", "login_success[unknown_device,unknown_ip]"],
                       "new_device[unknown_ip]", family_hint="hop")
    gate([generic, specific], [d])
    assert generic.status == "rejected" and generic.legit_matches > 1
    assert specific.status == "promoted"


def test_learning_loop_promotes_and_helps_unseen_round(tmp_path, stealth7):
    d = Path(_run(stealth7, damp=1.0, save=True, run_id="pytest-learn-s7")["out_dir"])
    store = PatternStore(tmp_path / "store.json")
    res = learn([d], store, replay=[(7, "stealth")], damp=1.0)
    assert res["regression"]["ok"] and store.promoted()
    assert (tmp_path / "store.json").exists()
    unseen = load_round(11, suite="stealth")
    without = _run(unseen, damp=1.0)["metrics"]["overall"]
    with_p = _run(unseen, damp=1.0, cfg=BlueConfig(patterns=store.promoted()))
    assert with_p["blue"]["pattern_hits"] > 0
    assert with_p["metrics"]["overall"]["mean_steps_early"] > without["mean_steps_early"]
    assert with_p["metrics"]["overall"]["takeovers"] <= without["takeovers"]


def test_regression_replay_rolls_back_harmful_patterns(tmp_path):
    store = PatternStore(tmp_path / "s.json")
    harmful = Pattern(["login_success", "payment"], "transfer", family_hint="harmful", status="promoted")
    from nemesis.learn.loop import regression
    rep = regression(store, [harmful], replay=[(7, "standard")], damp=0.0)
    assert not rep["ok"] and rep["reasons"]


def test_full_system_wrong_locks_and_vault(stealth7):
    for rnd in (load_round(7), load_round(11), stealth7):
        m = _run(rnd)["metrics"]
        assert m["legit"]["accounts_wrongly_locked"] == 0
        assert not m["vault_breached"] and m["overall"]["takeovers"] == 0


def test_ring_hunter_links_accounts(stealth7):
    r = _run(stealth7, damp=1.0)
    assert r["blue"]["rings_found"] >= 1 and r["blue"]["ring_searches"] <= 60


def test_rules_only_baseline_uses_no_memory_or_llm():
    r = _run(load_round(7), cfg=BlueConfig(policy="rules-only"))
    assert r["budget"]["memory_calls_total"] == 0 and r["blue"]["est_llm_calls_if_real"] == 0


def test_every_event_is_explained():
    rnd = load_round(7)
    from nemesis.blue.llm import FakeLLM
    from nemesis.blue.pipeline import BluePipeline
    from nemesis.memory.local import LocalMemory
    blue = BluePipeline(rnd.history, LocalMemory(Budget(10**9, 10**9), "t"), FakeLLM(), "m", "m")
    for e in rnd.events[:600]:
        blue.handle(e)
    assert len(blue.decision_log) == 600
    assert all(d["why"] and d["by"] for d in blue.decision_log)


def test_verifier_never_softens_large_money_movement():
    from nemesis.blue.agents.verifier import Verifier
    from nemesis.blue.llm import FakeLLM
    from nemesis.blue.rules import Profile, Tier0
    from nemesis.sim.models import Decision, Event, EventType
    v = Verifier(FakeLLM(), "m")
    prof = Profile(devices={"d"}, ips={"i"})
    e = Event(1, 100, "a", EventType.TRANSFER, "d", "i", "c", amount=9000)
    final, info = v.review(e, Tier0(0.9, [], 6, True, True, 9.0), prof, [], Decision.BLOCK, Decision.STEP_UP, "x")
    assert final == Decision.BLOCK and info["verifier"]["not_allowed_because"]
    e2 = Event(2, 100, "a", EventType.LOGIN_SUCCESS, "d", "i", "c")
    final2, _ = v.review(e2, Tier0(0.5, [], 2, True, False), prof, [], Decision.STEP_UP, Decision.ALLOW, "x")
    assert final2 == Decision.ALLOW  # established device and network: innocent


@pytest.mark.parametrize("red", ["scripted", "adaptive", "nemesis.arena.red_examples:AdaptiveRed"])
def test_arena_runs_and_red_sees_only_outcomes(red):
    res = run_arena(seed=7, red=red, memory_kind="local", llm_provider="fake", settings=Settings(),
                    budget=Budget(10**9, 10**9), n_attackers=4, action_budget=20, save=False)
    assert len(res["attackers"]) == 4
    for a in res["attackers"].values():
        assert a["actions_used"] <= 20
        assert all(o in ("ok", "challenged", "locked", "declined") for _, o in a["history"])
    assert res["stopped_early"] is None


def test_dashboard_renders(stealth7):
    d = Path(_run(stealth7, save=True, run_id="pytest-dash-s7")["out_dir"])
    html = write_dashboard(d).read_text(encoding="utf-8")
    assert "kill chain" in html and "Decision traces" in html and "<script" not in html


class _AlwaysBlockLLM:
    """Stub of a real LLM that over-blocks (what gpt-oss did on lost-phone customers in the live run)."""
    is_fake = False

    def structured(self, *, out_model, **kw):
        from nemesis.blue.llm import LLMResult
        from nemesis.blue.schemas import CoordinatorOut, SignalOut, VerifierOut
        if out_model is CoordinatorOut:
            data = CoordinatorOut(decision="block", stage_estimate=4, predicted_next_step="x", evidence_ids=[],
                                  rationale="attacker controls recovery")
        elif out_model is VerifierOut:
            data = VerifierOut(innocent_explanation="none", confidence=0.1, recommend="block")
        else:
            data = SignalOut(severity=0.35, signal_type="x", step_hint=3, rationale="x")  # moderate signals
        return LLMResult(data, 0, 0, "stub")


def test_block_ceiling_holds_against_an_overblocking_model():
    from nemesis.blue.pipeline import BluePipeline
    from nemesis.memory.local import LocalMemory
    rnd = load_round(11, suite="stealth")
    blue = BluePipeline(rnd.history, LocalMemory(Budget(10**9, 10**9), "t"), _AlwaysBlockLLM(), "m", "m")
    for e in rnd.events:
        blue.handle(e)
    blocks = [t for t in blue.traces if t["decision"] == "block"]
    capped = [t for t in blue.traces if t.get("ceiling")]
    assert capped, "the stub always says block; some of those must be capped"
    money = ("transfer", "vault_access", "payment", "new_payee")
    for t in blocks:  # every block that survived has hard evidence behind it
        assert t["floor"] == "block" or (t["recovery_seen"] and t["risk"] >= 0.65) or \
            (t["event"].split()[2] in money and t["risk"] >= 0.85), t
