# Arena results: what an adaptive attacker found

Offline (rules stand in for the LLM at worst-case leniency, `--fake-damp 1.0`; local memory). Red is the no-LLM
`adaptive` baseline: when challenged it burns its device and network and comes back later; its team shares which
action types got caught and stops using them; it stays in the victim's city and hours and keeps amounts modest.

## Before the fixes: 6 of 6 accounts breached, vault included

Co-evolution, blue without learned patterns and not learning, red keeping its team memory between rounds:

| Round | Breaches | Vault | Mean depth |
|---|---|---|---|
| 0 | 0 | safe | 3.67 |
| 1 | **6** | **BREACHED** | 6.0 |
| 2 | **6** | **BREACHED** | 6.0 |
| 3 | **6** | **BREACHED** | 6.0 |

After round 0 red's team memory said: device enrolment, contact change and password reset get you caught. So in
round 1 every attacker skipped them. Each one did three quiet logins on three days from one proxy in the victim's
city, then added a payee, made a small payment and moved the money. The vault attacker's trace:

```
day 2 11:00 login_success   allow (login-agent)  unknown_device, unknown_ip  severity 0.3, risk 0.30
day 3 11:00 login_success   allow (login-agent)  unknown_device, unknown_ip  severity 0.3, risk 0.41
day 4 11:00 login_success   allow (login-agent)  unknown_device, unknown_ip  severity 0.3, risk 0.45
day 4 13:00 new_payee       allow (tier0)        score 0.2
day 4 14:00 payment         allow (tier0)        score 0.0
day 4 16:00 vault_access    allow (tier0)        score 0.3          <- the guardrail never ran
```

## The blue holes, and the fixes

1. **The vault guardrail only ran on escalated events.** "Vault access always needs step-up" lived in the
   coordinator, which only sees events the tier-0 rules escalate. **Fix:** vault access always goes to the
   coordinator.
2. **An attacker could earn device trust passively.** Three allowed logins on two or more days made the device
   "normal", even though it had only ever appeared from networks the customer never uses. From then on the
   payee, payment and vault access looked routine. **Fix:** passive trust now also needs at least one use from a
   network the customer already uses; otherwise only a passed OTP makes a device trusted.
3. **A contact change counted as "recovery already abused" on itself.** So it was blocked ("step-up would reach
   the attacker"), when the OTP for that very change still goes to the owner's original number. A lost-phone
   customer was locked. **Fix:** only earlier recovery changes count.
4. **A recovery change the customer had confirmed by OTP still counted as suspicious.** The next day, that
   customer's new-phone login was blocked. **Fix:** a recovery change verified by an OTP to the original number is
   the customer's own and no longer counts.
5. Found while checking fix 1: **"vault access with a risky signal" always blocked**, so the vault owner was locked
   out the day after an attacker probed their account. **Fix:** block only when an unconfirmed recovery change
   happened in the last 72 hours (then an OTP may reach the attacker); otherwise step up, which stops an attacker
   just as well.

The arena itself had two holes, fixed before any of this:
- Red labelled its own kill-chain steps, so a login labelled "objective" would have counted as a breach. The
  arena now assigns the scored step (`referee_step`).
- A challenged attacker was silently dropped, so "retry with a new identity" was impossible. Now only a lock ends
  an attacker.

## After the fixes

| Blue | Round 0 | Round 1 | Round 2 | Round 3 |
|---|---|---|---|---|
| no patterns, not learning | 3.67 | 5.0 | 5.0 | 4.67 |
| no patterns, learning (6 patterns promoted after round 0) | 3.67 | **2.17** | **2.17** | **2.17** |
| 10 vetted patterns, learning | 2.17 | 2.17 | 2.17 | 2.17 |

The numbers are mean depth reached (of 6). 0 breaches, vault safe and 0 wrong locks in every round. False
step-ups were 4–9 per round out of about 1,700 customer events.

Single runs on seed 7: depth 3.67 with shared memory vs 5.0 with private memory, both with 0 breaches.

**Reading:** with team memory, even a simple red agent finds the gaps a fixed rule set leaves. Blue that learns
from the fight closes them after one round: its postmortem turned red's round-0 attempts into 6 patterns, and red
never got past credential access again. That is the "remember the attacker" loop working in both directions.

Offline evaluations after the fixes: the full system still stops 44/44 stealth and 76/76 scripted attacks at
worst case with 0 wrong locks. False step-ups rose from about 16 to 22 per three seeds: the price of stricter
device trust. Tables: [eval-offline-worstcase.md](eval-offline-worstcase.md),
[eval-offline-rulelevel.md](eval-offline-rulelevel.md). Regression tests for every fix are in `tests/test_arena.py`.
