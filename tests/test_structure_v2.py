"""
Structure engine v2 (Item C): ATR zigzag swings, labels, alignment,
and the no-look-ahead proof.

Run: python tests/test_structure_v2.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import structure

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


def _bars(closes, start=1700000000, step=3600, spread=1):
    bars = []
    for i, close in enumerate(closes):
        bars.append({
            "time": start + i * step,
            "open": close - 0.25, "high": close + 0.5,
            "low": close - 0.5, "close": close,
            "volume": 10, "spread": spread,
        })
    return bars


print("1. ATR ZIGZAG SWINGS + LABELS")

# 100 -> 115 (swing high), -> 105 (swing low), -> 118 (higher high),
# -> 108 (higher low), -> 112: with ATR ~1-2 the 1.0x multiple
# confirms each extreme after a 10-13 point retracement.
closes = (
    [100 + i for i in range(16)]
    + [114 - i for i in range(10)]
    + [106 + i for i in range(13)]
    + [117 - i for i in range(10)]
    + [108 + i for i in range(5)]
)
bars = _bars([float(c) for c in closes])
swings = structure.find_swings(bars, atr_multiple=1.0)

high_labels = [p["label"] for p in swings["highs"]]
low_labels = [p["label"] for p in swings["lows"]]

check("a higher high is labelled", "HIGHER_HIGH" in high_labels,
      str(high_labels))
check("a higher low is labelled", "HIGHER_LOW" in low_labels,
      str(low_labels))
check("first pivots are labelled FIRST_*",
      swings["highs"][0]["label"] == "FIRST_HIGH"
      or swings["lows"][0]["label"] == "FIRST_LOW",
      f"{high_labels} {low_labels}")
check("every swing confirms strictly after its pivot bar",
      all(p["index"] < p["confirmed_index"]
          for p in swings["highs"] + swings["lows"]))

reading = structure.read_structure(bars)
check("read_structure reports UPTREND on the synthetic",
      reading["trend"] == "UPTREND", str(reading.get("trend")))
check("read_structure carries labelled pivots",
      bool(reading["pivots"])
      and all("label" in p for p in reading["pivots"]))

print("\n2. NO LOOK-AHEAD (truncation invariance)")

from data import history as hist

# _isolation points DATA_DIR at a temp dir; read the real store by
# explicit root so this test exercises production-shaped data.
_real_root = os.path.join(ROOT, "data", "history")
real = hist.read_rows("BTCUSD", "H1", root=_real_root)[-600:]

if len(real) >= 300:
    full = structure.find_swings(real, atr_multiple=1.0)
    ok = True
    detail = ""
    for cut in (200, 350, 500):
        truncated = structure.find_swings(real[:cut], atr_multiple=1.0)
        expected = [
            p for p in full["highs"] + full["lows"]
            if p["confirmed_index"] < cut
        ]
        got = truncated["highs"] + truncated["lows"]
        key = lambda p: (p["index"], p["kind"], p["price"])
        if sorted(map(key, got)) != sorted(map(key, expected)):
            ok = False
            detail = (
                f"cut {cut}: got {len(got)} pivots, "
                f"expected {len(expected)} confirmed by then")
            break
    check("truncated series reproduces exactly the pivots confirmed "
          "by then (no look-ahead)", ok, detail)
else:
    check("real H1 series available for truncation test", False,
          f"only {len(real)} bars")

print("\n3. MULTI-TIMEFRAME ALIGNMENT")

def _reading(trend):
    return {"trend": trend}

multi = structure.read_structure_multi({})
check("empty input aligns to 0.0", multi["_alignment"] == 0.0)

# Synthetic alignment via the public helper on fabricated readings:
# exercise the weighting through read_structure_multi with real
# series is covered by the truncation data above; here the signed
# weights are checked through _TREND_SIGN composition indirectly
# by monkey-feeding series with obvious trends.
up = _bars([float(c) for c in closes])
down = _bars([300.0 - float(c) for c in closes])
mixed = structure.read_structure_multi(
    {"D1": up, "H4": down, "H1": up})
check("D1/H4/H1 alignment weights (2/2/1) applied",
      mixed.get("_alignment") is not None
      and mixed["D1"]["trend"] == "UPTREND"
      and mixed["H4"]["trend"] == "DOWNTREND",
      str({k: v.get("trend") for k, v in mixed.items()
           if isinstance(v, dict)}))
check("alignment is their weighted mean (2-2+1)/5 = 0.2",
      mixed.get("_alignment") == 0.2, str(mixed.get("_alignment")))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
