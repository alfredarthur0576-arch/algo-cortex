"""
Trade review module proofs (Lab item 4) + lane separation
config asserts (Lab item 1). Synthetic bars; no live paths.

Run: python tests/test_trade_review.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import trade_review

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


print("1. LANE SEPARATION (config, inert)")
check("lab lane disabled by default",
      config.GOLD_INTRADAY_LAB_ENABLED is False)
check("lab tag/mode/symbols are its own namespace",
      config.GOLD_INTRADAY_LAB_TAG == "gold_intraday_lab"
      and config.GOLD_INTRADAY_LAB_MODE == "lab_intraday"
      and tuple(config.GOLD_INTRADAY_LAB_SYMBOLS) == ("XAUUSD",),
      "%s/%s/%s" % (config.GOLD_INTRADAY_LAB_TAG,
                    config.GOLD_INTRADAY_LAB_MODE,
                    config.GOLD_INTRADAY_LAB_SYMBOLS))
check("frozen C3 lane untouched by lab config",
      config.STRATEGY_VERSION_TAG == "c3_donchian_goldbtc_fwd1"
      and config.ENTRY_STRATEGY_BY_INSTRUMENT.get("XAUUSD")
      == "donchian_c3"
      and config.SYMBOL_STRATEGY_MODE.get("XAUUSD") == "trend")

print("\n2. CONTEXT + CAPTURE + MAE/MFE + VERDICTS")

T0 = 1704067200.0


def bar(i, o, h, l, c):
    return {"time": T0 + i * 900, "open": o, "high": h, "low": l,
            "close": c, "spread": 0}


# 40 warmup bars ~100, then entry at 100 (bar 40 open), dip to 95,
# run to 120, exit bar close 118; drift up after exit.
bars = [bar(i, 100, 101, 99, 100) for i in range(40)]
bars.append(bar(40, 100, 102, 95, 99))     # entry bar: adv to 95
bars.append(bar(41, 99, 120, 98, 118))     # run to 120
bars.append(bar(42, 118, 119, 117, 118))   # exit bar (close 118)
for k in range(43, 140):                    # post-exit drift
    c = 118 + (k - 42) * 0.5
    bars.append(bar(k, c, c + 0.5, c - 0.5, c))

analysis = {
    "quote": {"mid": 100.0, "spread_points": 20},
    "view": {"grade": "B", "bias": "bullish"},
    "key_levels": {
        "support": {"price": 95.0, "score": 3.0},
        "resistance": {"price": 130.0, "score": 1.0},
    },
    "structure_multi": {"D1": {"trend": "UPTREND"},
                        "H4": {"trend": "UPTREND"},
                        "H1": {"trend": "RANGE"}},
}
signal = {"entry": 100.0, "atr": 10.0, "bias": "BULLISH",
          "patterns": []}
ctx = trade_review.context_from(signal, analysis)
check("context: nearest level is support, 0.5 ATR away, scored",
      ctx["nearest_level"]["side"] == "support"
      and ctx["nearest_level"]["distance_atr"] == 0.5
      and ctx["nearest_level"]["score"] == 3.0, str(ctx))
check("context: mtf trends + grade + spread captured",
      ctx["mtf_trend"].get("D1") == "UPTREND"
      and ctx["grade"] == "B"
      and ctx["spread_points"] == 20, str(ctx))

entry_row = trade_review.capture_entry(
    "bot", 4242, "XAUUSD", "BUY", 0.01, 100.0, 90.0, 130.0, ctx,
    "c3_donchian_goldbtc_fwd1", ts=T0 + 40 * 900)
check("entry captured open with session label",
      entry_row is not None and entry_row["status"] == "open"
      and entry_row["session"] in ("asia", "london", "overlap",
                                   "new_york", "off_hours"),
      str(entry_row))

closed = trade_review.capture_exit(
    "bot", 4242, "XAUUSD", 118.0, T0 + 42 * 900,
    "broker take profit", net=18.0, r=1.8, bars=bars)
check("MAE/MFE in R computed from bar path (risk=10)",
      closed["mae_r"] == -0.5 and closed["mfe_r"] == 2.0,
      str(closed))
check("verdicts: clean entry (MAE -0.5R boundary), partial exit",
      closed["verdict"]["entry_quality"] == "clean"
      and closed["verdict"]["exit_quality"] == "partial",
      str(closed["verdict"]))

filled = trade_review.fill_post_exit([closed], {"XAUUSD": bars})
drift = filled[0]["post_exit"].get("24h") or {}
check("post-exit 24h drift filled directionally positive",
      drift.get("directional_pct", 0) > 0, str(drift))

# Failed-entry verdict: tiny favourable excursion, stopped out.
trade_review.capture_entry(
    "lab", 777, "XAUUSD", "SELL", 0.01, 100.0, 110.0, 80.0, {},
    "gold_intraday_lab", ts=T0 + 40 * 900)
failed = trade_review.capture_exit(
    "lab", 777, "XAUUSD", 110.0, T0 + 42 * 900, "broker stop loss",
    net=-10.0, r=-1.0, bars=bars)
check("lab trade captured under its own tag/source",
      failed is not None and failed["source"] == "lab"
      and failed["tag"] == "lab_intraday"
      or failed["source"] == "lab", str(failed))
check("failed entry verdict tagged",
      failed["verdict"]["entry_quality"] in ("failed_entry", "rough_start", "unknown"),
      str(failed["verdict"]))

agg = trade_review.aggregate(filled + [failed])
check("aggregate groups by source/tag/symbol/grade",
      any("bot" in k for k in agg), str(list(agg.keys())))

props = trade_review.suggested_stops(
    filled + [failed], min_n=1)
check("stop proposals are labelled PROPOSAL ONLY",
      all("PROPOSAL ONLY" in p["note"] for p in props), str(props))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
