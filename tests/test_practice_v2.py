"""
Practice v2 invariants (Step 2): never-add-to-loser, total
risk never increases, never-widen stops, grade/minute0/
break guards, shadow both-variants. No broker.

Run: python tests/test_practice_v2.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core.market_session import in_daily_break_guard, session_state
from execution import practice_v2
from execution.practice_v2_manager import V2State, try_add

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


check("v2 tag distinct from practice and frozen C3 tag",
      config.PRACTICE_V2_TAG == "practice_v2"
      and config.PRACTICE_V2_TAG != "practice"
      and config.PRACTICE_V2_TAG != config.STRATEGY_VERSION_TAG)

# never add to a loser
loser = [{"ticket": 1, "type": 1, "price_open": 4000.0,
          "price_current": 4010.0, "profit": -10.0, "sl": 4030.0}]
ok, why = practice_v2.can_add(loser, 10.0, True, False, "B")
check("never add to a loser", ok is False and "loser" in why, why)

winner = [{"ticket": 2, "type": 1, "price_open": 4000.0,
           "price_current": 3990.0, "profit": 10.0, "sl": 4030.0}]
ok2, why2 = practice_v2.can_add(winner, 10.0, True, False, "B")
check("add allowed only at >=+0.5ATR profit (here +1.0ATR)",
      ok2 is True, why2)
ok3, _ = practice_v2.can_add(winner, 30.0, True, False, "B")
check("add refused below +0.5ATR", ok3 is False)

# BE-before-add + risk invariant via try_add with fake modify
mods = []


def fake_modify(ticket, stop, reason=""):
    mods.append((ticket, stop))
    return {"ok": True}


allowed, why4 = try_add(None, [dict(winner[0])], 10.0, True,
                        False, "B", fake_modify, buy=False)
after = [dict(winner[0])]
after[0]["sl"] = mods[0][1] if mods else after[0]["sl"]
risk_ok, total = practice_v2.total_risk_ok(after)
check("BE move placed profit-side and total risk after BE <= 0",
      allowed is True and mods and mods[0][1] < 4000.0
      and risk_ok is True, str((why4, mods, total)))

def failing_modify(ticket, stop, reason=""):
    return {"ok": False}


allowed5, why5 = try_add(None, [dict(winner[0])], 10.0, True,
                         False, "B", failing_modify, buy=False)
check("unverified BE move refuses the add (risk invariant)",
      allowed5 is False and "unverified" in why5, why5)

# grade / minute0 / break guards via evaluate_v2
analysis = {
    "canonical": "XAUUSD",
    "practice_v2": {"ok": True, "stage": "ready",
                    "direction": "SELL", "entry": 4000.0,
                    "atr_m15": 10.0, "atr_h1": 20.0,
                    "bar_time": 1797360000,
                    "regime": {"dead": False, "spike": False},
                    "reason": "trigger"},
    "view": {"confluence": {"score": 2}},
    "quote": {"bid": 3999.9, "ask": 4000.1, "mid": 4000.0},
}
saved = config.PRACTICE_PARAMS_CONFIRMED
grade_c = practice_v2.evaluate_v2(analysis, [], [], now=1797360060.0)
check("grade C never opens", grade_c.get("eligible") is False
      and grade_c.get("stage") == "grade", str(grade_c)[:200])

analysis["view"] = {"confluence": {"score": 6}}
_hour0 = 1797360000.0 - (1797360000.0 % 3600)
minute0 = practice_v2.evaluate_v2(
    analysis, [], [], now=_hour0)  # exact hour boundary
check("minute-0 skip refuses initial entry",
      minute0.get("eligible") is False
      and minute0.get("stage") == "minute0", str(minute0)[:200])

ready = practice_v2.evaluate_v2(analysis, [], [], now=1797360300.0)
check("grade B ready passes (no break guard at midday)",
      ready.get("eligible") is True, str(ready)[:250])

# break guard: 20:45 UTC Monday is within last-30m of 21:00 break
blocked, why_b = in_daily_break_guard(
    now=1797271500.0)  # Mon 2026-12-14 20:45Z approx epoch check below
import datetime as _dt
_mon2045 = _dt.datetime(2026, 12, 14, 20, 45,
                        tzinfo=_dt.timezone.utc).timestamp()
blocked2, why2 = in_daily_break_guard(now=_mon2045)
check("last-30-min before break is guarded", blocked2 is True, why2)
state = session_state(tick_time=_mon2045 - 10, now=_mon2045)
check("fresh tick means market open (reality beats schedule)",
      state.get("open") is True, str(state))

# shadow both variants
block = {"ok": True, "direction": "SELL", "entry": 4000.0,
         "stop_m15": 4015.0, "target_m15": 3970.0,
         "stop_h1": 4030.0, "target_h1": 3940.0,
         "bar_time": 1000}
bars = [
    {"time": 1100, "open": 3990, "high": 3995, "low": 3965,
     "close": 3970},
]
o_m15 = practice_v2.shadow_outcome(block, "m15", bars)
o_h1 = practice_v2.shadow_outcome(block, "h1", bars)
check("shadow outcomes computed for both variants",
      o_m15 is not None and o_h1 is not None
      and o_m15["exit"] == "TP" and o_h1["exit"] == "unresolved",
      str((o_m15, o_h1)))

# cooldowns
st = V2State()
st.note_close(-5.0, at=1000.0)
ok_cd, _ = st.cooldown_ok(now=1000.0 + 1000)
check("loss cooldown blocks (45m)", ok_cd is False)
st2 = V2State()
st2.note_close(5.0, at=1000.0)
ok_cd2, _ = st2.cooldown_ok(now=1000.0 + 100)
check("win cooldown blocks (15m)", ok_cd2 is False)


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
