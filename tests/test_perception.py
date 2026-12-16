"""
Entry-model perception proofs (Stage 1, preregistered
2026-12-16 in docs/ENTRY_MODEL_PLAN.md):
- Look-ahead: detector output on a truncated series equals the
  full-series output restricted to what was knowable at the cut.
- FVG lifecycle: size filter, close-through invalidation, wick
  touch = mitigated (not invalidated), expiry.
- Equal pools tolerance; displacement threshold; session pools
  prior-completed only; scoring formula; nearest-3 selection;
  NY17:00 boundary availability differs from UTC midnight.

Run: python tests/test_perception.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import perception as P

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


BASE = int(datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc).timestamp())

# ---- FVG lifecycle fixture -------------------------------------------
# 30 quiet bars (range ~2), then a bullish gap at index 31-33ish,
# a wick-touch (mitigation, no invalidation), then close-through.
bars = []
for i in range(30):
    t = BASE + i * 900
    bars.append(mkbar(t, 3700.0, 3701.0, 3699.0, 3700.0))
# i=30: bar before gap (high 3701)
bars.append(mkbar(BASE + 30 * 900, 3700.0, 3701.0, 3699.0, 3700.5))
# i=31: middle displacement bar
bars.append(mkbar(BASE + 31 * 900, 3700.5, 3704.0, 3700.0, 3703.5))
# i=32: gap bar: low 3702.5 > prev high 3701 -> bullish FVG [3701, 3702.5]
bars.append(mkbar(BASE + 32 * 900, 3703.5, 3705.0, 3702.5, 3704.5))
# i=33: wick into zone (low 3701.5) but closes above -> mitigated only
bars.append(mkbar(BASE + 33 * 900, 3704.5, 3705.0, 3701.5, 3704.0))
# i=34: close through zone bottom (3701) -> invalidated
bars.append(mkbar(BASE + 34 * 900, 3704.0, 3704.5, 3700.0, 3700.5))
for i in range(35, 40):
    bars.append(mkbar(BASE + i * 900, 3700.5, 3701.5, 3699.5, 3700.5))

zones = P.fvg_zones(bars)
bull = [z for z in zones if z["direction"] == "BULLISH"
        and z["formed_index"] == 32]
check("bullish FVG formed at the gap bar with preregistered size>=0.25ATR",
      len(bull) == 1 and bull[0]["bottom"] == 3701.0
      and bull[0]["top"] == 3702.5 and bull[0]["size"] >= 0.25 * bull[0]["atr_at_formation"],
      str(zones)[:400])
if bull:
    z = bull[0]
    check("wick touch mitigates but does not invalidate; close-through does",
          z["first_touch_index"] == 33 and z["invalidated_index"] == 34,
          str(z))
    check("active_at(33) includes zone, active_at(34) excludes it",
          z in P.fvg_active_at(zones, 33)
          and z not in P.fvg_active_at(zones, 34))
    check("unmitigated before touch, mitigated after",
          z in P.fvg_unmitigated_at(zones, 32)
          and z not in P.fvg_unmitigated_at(zones, 33))

# Expiry: same fixture, short expiry override.
zones_short = P.fvg_zones(bars, expiry_bars=2)
b2 = [z for z in zones_short if z["direction"] == "BULLISH"
      and z["formed_index"] == 32]
check("expiry index = formed + expiry_bars; inactive at expiry",
      b2 and b2[0]["expiry_index"] == 34
      and b2[0] not in P.fvg_active_at(zones_short, 34), str(b2))

# ---- Look-ahead truncation invariance -------------------------------
full_fvgs = P.fvg_zones(bars)
trunc_fvgs = P.fvg_zones(bars[:34])   # cut before close-through bar 34
full_formed = {(z["formed_index"], z["direction"], z["top"], z["bottom"])
               for z in full_fvgs if z["formed_index"] < 34}
trunc_formed = {(z["formed_index"], z["direction"], z["top"], z["bottom"])
                for z in trunc_fvgs}
check("look-ahead: FVG formations identical under truncation",
      full_formed == trunc_formed, str((full_formed, trunc_formed)))

full_disp = P.displacement_bars(bars)
trunc_disp = P.displacement_bars(bars[:34])
check("look-ahead: displacement bars identical under truncation",
      [d["index"] for d in trunc_disp]
      == [d["index"] for d in full_disp if d["index"] < 34],
      str(([d["index"] for d in full_disp], [d["index"] for d in trunc_disp])))

thru = P.sweep_side(mkbar(0, 3705, 3706, 3698, 3703), 3700.0)
check("sweep_side: trade-through + close back inside = BUY",
      thru == "BUY")
check("sweep_side: bar entirely below level = no sweep",
      P.sweep_side(mkbar(0, 3705, 3706, 3698, 3699.5), 3710.0) is None)

# ---- Equal pools ------------------------------------------------------
def swing_bars():
    # Closes walk: up to a high, down past ATR, up to near-equal high,
    # down again - two confirmed highs within ~0.5 of each other.
    seq = [3700, 3706, 3712, 3708, 3700, 3694, 3698, 3706, 3711.5,
           3706, 3698, 3692, 3696, 3702]
    out = []
    for i, c in enumerate(seq):
        o = seq[i - 1] if i else c - 1
        out.append(mkbar(BASE + i * 900, o, max(o, c) + 1.0,
                         min(o, c) - 1.0, c))
    # pad history so ATR forms
    pad = [mkbar(BASE - (30 - i) * 900, 3700.0, 3704.0, 3696.0, 3700.0)
           for i in range(30)]
    return pad + out

sb = swing_bars()
pools = P.equal_pools(sb)
eq_highs = [p for p in pools if p["kind"] == "HIGH"]
check("equal highs cluster formed (>=2 swings within 0.10xATR)",
      len(eq_highs) >= 1 and eq_highs[0]["touches"] >= 2,
      str(pools)[:400])
trunc_pools = P.equal_pools(sb[:40])
check("look-ahead: equal pools under truncation are a subset (price/touches)",
      all(any(tp["price"] == fp["price"] and tp["touches"] <= fp["touches"]
              for fp in pools) for tp in trunc_pools),
      str((trunc_pools, pools))[:400])

# ---- Session pools: prior-completed only -----------------------------
sess_bars = []
day = BASE  # 2026-12-14 00:00Z
for h in range(24):
    for q in range(4):
        t = day + h * 3600 + q * 900
        hi = 3710.0 + h
        sess_bars.append(mkbar(t, 3700.0, hi, 3690.0, 3700.0))
# next day morning bars (so day-1 sessions are completed)
for h in range(8):
    t = day + 86400 + h * 3600
    sess_bars.append(mkbar(t, 3700.0, 3712.0, 3688.0, 3700.0))
pools_s = P.prior_session_pools(sess_bars, span_seconds=900)
asia_hi = [p for p in pools_s if p.get("session") == "asia"
           and p["kind"] == "HIGH"]
london_hi = [p for p in pools_s if p.get("session") == "london"
             and p["kind"] == "HIGH"]
_inst = P.session_instances(sess_bars, span_seconds=900)
_d1_asia = [x for x in _inst if x["day"] == "2026-12-14"
            and x["session"] == "asia"]
check("prior-completed Asia/London pools present with day-1 extremes",
      asia_hi and asia_hi[0]["price"] == 3712.0
      and london_hi and london_hi[0]["price"] == 3710.0 + 12
      and _d1_asia and _d1_asia[0]["high"] == 3710.0 + 6,
      str(pools_s)[:400])
check("kill-zone flag: 13:00Z in, 11:00Z out",
      P.is_kill_zone(day + 13 * 3600) is True
      and P.is_kill_zone(day + 11 * 3600) is False)

# ---- Period pools: UTC vs NY17:00 availability ------------------------
pp_utc = P.prior_period_pools(sess_bars, span_seconds=900, boundary="utc")
pp_ny = P.prior_period_pools(sess_bars, span_seconds=900, boundary="ny1700")
check("period pools exist under both boundaries (prev_day here; "
      "prev_week needs a full prior week in-series)",
      len(pp_utc) >= 2 and len(pp_ny) >= 2
      and any(p.get("session") == "prev_day" and p["kind"] == "HIGH"
              and p["price"] == 3733.0 for p in pp_utc),
      str((pp_utc, pp_ny))[:300])
_ny_avail = [p["available_from"] for p in pp_ny
             if p.get("session") == "prev_day"]
_utc_avail = [p["available_from"] for p in pp_utc
             if p.get("session") == "prev_day"]
check("NY17:00 availability anchored 17:00Z, UTC at midnight",
      _ny_avail and all(a % 86400 == 17 * 3600 for a in _ny_avail)
      and _utc_avail and all(a % 86400 == 0 for a in _utc_avail),
      str((_ny_avail, _utc_avail)))

# ---- Scoring + nearest selection --------------------------------------
lv = {"price": 3710.0, "touches": 3, "last_time": BASE,
      "types": ["swing", "period"]}
score = P.score_level(lv, 0.6, BASE + 30 * 86400)
expected = 0.6 * (0.4 + 0.6 * 3 / 5) * (1 / (1 + 30 / 30)) * 1.25
check("unified score formula exact (TF x touches x recency x overlap)",
      abs(score - expected) < 1e-9, str((score, expected)))

levels = [{"price": 3690.0}, {"price": 3695.0}, {"price": 3699.0},
          {"price": 3705.0}, {"price": 3710.0}, {"price": 3720.0},
          {"price": 3730.0}]
near = P.nearest_levels(levels, 3700.0)
check("nearest 3 below / 3 above by distance",
      [l["price"] for l in near["below"]] == [3699.0, 3695.0, 3690.0]
      and [l["price"] for l in near["above"]] == [3705.0, 3710.0, 3720.0],
      str(near))

# ---- Snapshot smoke -----------------------------------------------------
snap = P.perception_snapshot({"M15": sess_bars, "D1": sess_bars},
                             chart_tf="M15", span_seconds=900)
check("snapshot available with pdh/pdl keys + nearest blocks",
      snap.get("available") is True and "pdh" in snap and "pdl" in snap
      and "nearest" in snap, str(list(snap.keys())))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
