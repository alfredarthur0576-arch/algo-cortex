"""
v2 shadow-resolution starvation fix proofs (found 2026-12-16):
the resolver read a candles key that never exists. Helper must
return bars from (1) stashed raw candles, (2) history loader,
else []; and a real detector block must resolve to TP/SL once
bars are supplied (and stay unresolved with none - the old bug).

Run: python tests/test_v2_resolve_fix.py
"""

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.entry_strategy import observe_practice_v2
from execution.practice_v2 import shadow_outcome
from execution.practice_v2_manager import m5_bars_for_resolve
from indicators import atr as atr_fn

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


ANCHOR = int(datetime(2026, 12, 16, 10, 5, tzinfo=timezone.utc).timestamp())
NOW = ANCHOR + 60


def series(start, span, count, base=3700.0, step=0.05, rng=10.0,
           last_close=None):
    out = []
    price = base
    for i in range(count):
        o = price
        c = price + step
        if last_close is not None and i == count - 1:
            c = last_close
            o = c - step
        out.append(mkbar(start + i * span, o, max(o, c) + rng * 0.4,
                         min(o, c) - rng * 0.4, c))
        price = c
    return out


m5 = series(ANCHOR - 300 * 41, 300, 41, last_close=3710.5)
m15 = series(ANCHOR - 900 * 61, 900, 61)
h1 = series(ANCHOR - 3600 * 41, 3600, 41, rng=17.0)
atr_m15 = [x for x in atr_fn(m15, 14) if x][-1]
support = 3710.5 - 0.10 * atr_m15
block = observe_practice_v2(
    {"M5": m5, "M15": m15, "H1": h1}, quote={"mid": 3710.5},
    key_levels={"support": {"price": support, "score": 5.0},
                "resistance": {"price": 3760.0, "score": 5.0}},
    h1_trend="UPTREND", now=NOW)
check("fixture block triggers (precondition)",
      block.get("ok") is True and block.get("direction") == "BUY",
      str(block)[:300])

# Future bars: rally through the M15-variant target (3x ATR).
future = []
t = int(block["bar_time"]) + 300
price = 3710.5
for i in range(30):
    future.append(mkbar(t + i * 300, price, price + 6.0, price - 1.0,
                        price + 5.0))
    price += 5.0

bars_via_raw = m5_bars_for_resolve({"M5": future})
out = shadow_outcome(block, "m15", bars_via_raw, span_seconds=300)
check("with raw-candle bars the shadow signal resolves (TP)",
      out is not None and out.get("exit") == "TP", str(out))

out_none = shadow_outcome(block, "m15", m5_bars_for_resolve(None),
                          span_seconds=300)
check("with no bars it stays unresolved (the old starvation)",
      out_none is None or out_none.get("exit") == "unresolved",
      str(out_none))

loaded = m5_bars_for_resolve(None, loader=lambda: future)
out_hist = shadow_outcome(block, "m15", loaded, span_seconds=300)
check("history-loader fallback also resolves",
      out_hist is not None and out_hist.get("exit") == "TP",
      str(out_hist))

check("raw takes precedence over loader",
      m5_bars_for_resolve({"M5": future}, loader=lambda: []) == future)

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
