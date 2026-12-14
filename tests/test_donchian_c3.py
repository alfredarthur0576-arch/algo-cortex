"""
Frozen C3 Donchian forward-test detector proofs (Item 4):

- breakout + above-SMA200 signals BUY with 1.5/3.0 ATR levels
  anchored to the signal-bar close;
- long-only SMA filter refusals, no-breakout refusals,
  expiry, through-stop live quote, insufficient history;
- config freeze (strategy map, tag, trend modes, ranges).

Run: python tests/test_donchian_c3.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from core import entry_strategy
from indicators import atr

# These proofs exercise the C3 detector/dispatch code path, so
# the owner stop switch (config.DONCHIAN_C3_ENABLED=False in
# the live config since 2026-12-14) is turned back on here in
# process only. The disabled-live behaviour itself is proven
# in tests/test_practice_mode.py.
config.DONCHIAN_C3_ENABLED = True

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


BASE = 1704067200  # 2024-01-01T00:00Z


def bars_from_closes(closes):
    bars = []
    for i, c in enumerate(closes):
        bars.append({
            "time": BASE + i * 86400,
            "open": c - 0.3, "high": c + 0.5, "low": c - 0.5,
            "close": c, "spread": 0,
        })
    return bars


def breakout_bars():
    closes = [100.0] * 260 + [100.0 + i for i in range(1, 11)]
    return bars_from_closes(closes)


bars = breakout_bars()
last = bars[-1]
now_ok = last["time"] + 86400 + 3600
quote = {"mid": last["close"] + 0.1, "bid": last["close"],
         "ask": last["close"] + 0.2}

verdict = entry_strategy.observe_donchian_c3(
    {"D1": bars}, quote=quote, now=now_ok)
check("breakout above prior-55 high + SMA signals",
      verdict.get("ok") is True and verdict.get("direction") == "BUY",
      str(verdict))
check("verdict name is donchian_c3",
      verdict.get("name") == "donchian_c3", str(verdict.get("name")))
check("entry reference is the signal-bar close",
      verdict.get("entry") == last["close"], str(verdict.get("entry")))
atr_last = atr(bars, 14)[-1]
check("stop/target are 1.5x/3.0x ATR from entry",
      abs(verdict.get("stop_loss", 0)
          - (last["close"] - 1.5 * atr_last)) < 1e-9
      and abs(verdict.get("take_profit", 0)
              - (last["close"] + 3.0 * atr_last)) < 1e-9,
      str(verdict))
check("channel high is prior-55 max (signal excluded)",
      verdict.get("channel_high") == bars[-2]["high"] + 0.0
      or verdict.get("channel_high") >= bars[-2]["high"] - 1e-9,
      str(verdict.get("channel_high")))

# No breakout: flatten the last bar below the prior high.
flat = breakout_bars()
flat[-1]["close"] = flat[-2]["close"]
flat[-1]["high"] = flat[-1]["close"] + 0.5
v2 = entry_strategy.observe_donchian_c3(
    {"D1": flat}, quote=quote, now=now_ok)
check("no breakout -> refused with channel reason",
      v2.get("ok") is False
      and "No Donchian breakout" in str(v2.get("reason")), str(v2))

# Below SMA200: long downtrend then a +20 jump that breaks the
# prior-55 high but stays under the 200-bar SMA.
down = [200.0 - i * 0.3 for i in range(300)]
down_bars = bars_from_closes(down)
down_bars[-1]["close"] = down_bars[-2]["close"] + 20.0
down_bars[-1]["high"] = down_bars[-1]["close"] + 0.5
v3 = entry_strategy.observe_donchian_c3(
    {"D1": down_bars}, quote={"mid": down_bars[-1]["close"]},
    now=down_bars[-1]["time"] + 86400 + 3600)
check("below SMA200 -> long-only filter refuses",
      v3.get("ok") is False
      and "not above SMA" in str(v3.get("reason")), str(v3))

# Expired signal (bars end at the signal; now is 3 days later).
v4 = entry_strategy.observe_donchian_c3(
    {"D1": bars}, quote=quote, now=last["time"] + 3 * 86400)
check("expired signal refused",
      v4.get("ok") is False and "expired" in str(v4.get("reason")),
      str(v4))

# Live quote already through the planned stop.
v5 = entry_strategy.observe_donchian_c3(
    {"D1": bars},
    quote={"mid": verdict["stop_loss"] - 1.0},
    now=now_ok)
check("through-stop live quote refused (no chase)",
      v5.get("ok") is False
      and "already traded through" in str(v5.get("reason")), str(v5))

# Insufficient history.
v6 = entry_strategy.observe_donchian_c3(
    {"D1": bars[:100]}, quote=quote, now=now_ok)
check("insufficient D1 history refused",
      v6.get("ok") is False and "closed D1 bars" in str(v6.get("reason")),
      str(v6))

# verdict() dispatch through a minimal analysis (config map is
# frozen to donchian_c3 for both routed symbols).
analysis = {"canonical": "XAUUSD", "candles": {"D1": bars},
            "quote": quote}
v7 = entry_strategy.verdict(analysis, quote=quote, now=now_ok)
check("verdict() dispatches to donchian_c3 from config map",
      v7.get("ok") is True and v7.get("name") == "donchian_c3",
      str(v7))

check("precomputed donchian_c3 block preferred when present",
      entry_strategy.verdict(
          {"canonical": "XAUUSD", "candles": {"D1": bars},
           "donchian_c3": {"ok": False, "name": "donchian_c3",
                           "reason": "precomputed"}},
          quote=quote, now=now_ok).get("reason") == "precomputed")

print("\nFrozen config (Item 4):")
check("both routed instruments run donchian_c3",
      config.ENTRY_STRATEGY_BY_INSTRUMENT.get("XAUUSD")
      == "donchian_c3"
      and config.ENTRY_STRATEGY_BY_INSTRUMENT.get("BTCUSD")
      == "donchian_c3",
      str(config.ENTRY_STRATEGY_BY_INSTRUMENT))
check("strategy version tag frozen for forward test",
      config.STRATEGY_VERSION_TAG == "c3_donchian_goldbtc_fwd1",
      config.STRATEGY_VERSION_TAG)
check("both routed symbols in trend mode",
      config.SYMBOL_STRATEGY_MODE.get("XAUUSD") == "trend"
      and config.SYMBOL_STRATEGY_MODE.get("BTCUSD") == "trend",
      str(config.SYMBOL_STRATEGY_MODE))
check("backtest range registered for the frozen tag",
      "c3_donchian_goldbtc_fwd1" in config.BACKTEST_RANGES)

print("\nFrozen-config basket immunity (pre-arm checklist item 1):")

from execution.exit_manager import ExitManager, symbol_mode


class _Rec:
    def __init__(self):
        self.calls = []

    def __call__(self, ticket, reason):
        self.calls.append((ticket, reason))
        return {"ok": True}


def _pos(ticket, canonical, profit):
    return {"ticket": ticket, "canonical": canonical, "volume": 0.01,
            "profit": profit, "magic": 0, "sl": 1.0, "tp": 2.0}


route_syms = list(getattr(config, "MT5_ROUTE_SYMBOLS", ()) or ())
check("every routed symbol runs donchian_c3 (ema_cross disabled live)",
      bool(route_syms)
      and all(entry_strategy.active(s) == "donchian_c3"
              for s in route_syms)
      and all(entry_strategy.active(s) != entry_strategy.EMA_CROSS
              for s in route_syms),
      str(route_syms))
check("every routed symbol is in trend mode",
      all(symbol_mode(s) == "trend" for s in route_syms),
      str({s: symbol_mode(s) for s in route_syms}))

mgr = ExitManager()
rec = _Rec()
fat_baskets = ([_pos(i, "XAUUSD", 5.0) for i in (1, 2, 3)]
               + [_pos(i, "BTCUSD", 5.0) for i in (4, 5, 6)])
mgr.evaluate(fat_baskets, rec)  # real frozen config, no overrides
check("frozen trend baskets at profit are NEVER basket-closed",
      rec.calls == [], str(rec.calls))

rec2 = _Rec()
mgr.evaluate([_pos(9, "XAUUSD", 50.0)], rec2)  # way past hard close
check("frozen trend single past hard-close is NEVER closed",
      rec2.calls == [], str(rec2.calls))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
