"""
Entry-quality lab proofs (preregistered 2026-12-17):
- Y2 confirmation: directional closed M15 candle required,
  chase skip when price already moved >0.5xATR(H1), fill =
  next open + 0.05xATR adverse.
- Risk card COUNTER-REGIME flag fields.
- H1 shadow decision record builder shape.
- Hourly lane golden fixture still exact (unchanged).

Run: python tests/test_entry_quality_lab.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from execution.practice_lane import h1_shadow_record
from execution.risk_guard import build_risk_card
from tools.entry_quality_lab import y2_entry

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


def mkbar(t, o, h, l, c):
    return {"time": t, "open": o, "high": h, "low": l, "close": c}


BASE = int(datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc).timestamp())
# M15 bars from the H1 close: down candle, up candle (confirm),
# next bar open 3702 (fill bar).
m15 = [
    mkbar(BASE, 3700.0, 3701.0, 3698.0, 3699.0),          # bearish
    mkbar(BASE + 900, 3699.0, 3703.0, 3698.5, 3702.0),    # bullish confirm
    mkbar(BASE + 1800, 3702.0, 3704.0, 3701.0, 3703.0),   # fill bar
    mkbar(BASE + 2700, 3703.0, 3705.0, 3702.0, 3704.0),
]
times = [int(b["time"]) for b in m15]
fill, fill_ts, reason = y2_entry(m15, times, BASE, True, 3700.0, 16.0)
check("Y2 confirms on bullish close, fills next open +0.05xATR adverse",
      fill is not None and abs(fill - (3702.0 + 0.8)) < 1e-9
      and fill_ts == BASE + 1800 and reason is None,
      str((fill, fill_ts, reason)))

# Chase: confirmation close already >0.5xATR (8.0) above H1 close.
m15_chase = [
    mkbar(BASE, 3700.0, 3712.0, 3699.0, 3711.0),
    mkbar(BASE + 900, 3711.0, 3713.0, 3710.0, 3712.0),
]
fill2, _, reason2 = y2_entry(m15_chase, [int(b["time"]) for b in m15_chase],
                             BASE, True, 3700.0, 16.0)
check("Y2 chase skip when confirmation already moved >0.5xATR",
      fill2 is None and reason2 == "chase_skip", str((fill2, reason2)))

# No directional candle in 3 bars -> no confirmation.
m15_flat = [mkbar(BASE + i * 900, 3700.0, 3701.0, 3699.0, 3699.5)
            for i in range(4)]
fill3, _, reason3 = y2_entry(m15_flat, [int(b["time"]) for b in m15_flat],
                             BASE, True, 3700.0, 16.0)
check("Y2 no-confirmation skip after 3 adverse/flat M15 bars",
      fill3 is None and reason3 == "no_confirmation", str((fill3, reason3)))

# Risk card counter-regime flag.
card = build_risk_card("XAUUSD", "BUY", 0.01, 3700.0, 3676.0, 3748.0,
                       contract=100.0, counter_regime=True,
                       regime_line="D1 close 3694.75 vs SMA200 4196.49 — below (bear regime)")
check("risk card carries counter_regime + regime_line",
      card["counter_regime"] is True
      and "below" in card["regime_line"], str(card.get("regime_line")))

# H1 shadow record builder.
analysis = {
    "overall": {"bias": "BULLISH"}, "view": {"bias": "bullish"},
    "regime200": {"above": False, "sma200": 4196.49, "close": 3694.75},
    "structure_multi": {"D1": {"trend": "UPTREND"},
                        "H4": {"trend": "NARROWING"}},
    "quote": {"bid": 3700.0, "ask": 3700.2},
}
rec = h1_shadow_record(BASE, analysis,
                       {"opened": False, "stage": "hour_cap",
                        "plan": {"atr": 16.0, "entry": 3700.1}})
check("shadow record: stable id, regime fields, lane action reason",
      rec["decision_id"] == "h1shadow|%d|BULLISH" % BASE
      and rec["buy"] is True and rec["above200"] is False
      and rec["d1_trend"] == "UPTREND"
      and rec["lane_action"]["reason"] == "hour_cap"
      and rec["retro"] is False, str(rec)[:400])

# Replay hygiene validity (docs/REPLAY_HYGIENE.md)
from tools.entry_quality_lab import outcome_validity

_ok, _why = outcome_validity(-26.0, 24.65, 1000, 900)
check("validity: loss within 1.1x planned stop is valid",
      _ok is True, str((_ok, _why)))
_ok2, _why2 = outcome_validity(-30.0, 24.65, 1000, 900)
check("validity (amended rule): >1.1x loss with VALID inputs stays "
      "valid (genuine gap_loss, flagged by caller)",
      _ok2 is True and _why2 is None, str((_ok2, _why2)))
_ok3, _why3 = outcome_validity(-5.0, 24.65, 5000, 900)
check("validity: path starting after a store gap is INVALID",
      _ok3 is False and _why3 == "store_gap_at_entry", str((_ok3, _why3)))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
