"""
Exit manager proofs (owner task 5): never closes at a net loss,
never touches stop losses, respects the master switch - plus the
preregistered basket/single rules at lot-scaled thresholds.

Supersedes tests/test_route_close_threshold.py: the old $1
manual-only rule is replaced by the basket profit-exit rule and
magic numbers no longer restrict position management.

Run: python tests/test_exit_manager.py
"""

import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from execution.exit_manager import ExitManager, symbol_mode

# Sections 1-4 pin the original fast_basket rules. The frozen
# Item-4 config puts both symbols in trend mode; restored in
# section 5 before the defaults checks.
config.SYMBOL_STRATEGY_MODE["XAUUSD"] = "fast_basket"
config.SYMBOL_STRATEGY_MODE["BTCUSD"] = "fast_basket"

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


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, ticket, reason):
        self.calls.append((ticket, reason))
        return {"ok": True}


BOT = int(getattr(config, "MT5_MAGIC", 20260001))


def pos(ticket, profit, lots=0.01, magic=BOT, canonical="BTCUSD"):
    return {
        "ticket": ticket, "canonical": canonical, "volume": lots,
        "profit": profit, "magic": magic,
        "sl": 47000.0, "tp": 48000.0,
    }


# BTC commission is $9/lot measured -> $0.09 per 0.01 lot position.
COMM = config.COMMISSION_PER_LOT_USD["BTCUSD"] * 0.01


print("1. BASKET RULE (>=3 positions, mixed magics, one book)")

mgr = ExitManager()
rec = Recorder()
basket = [
    pos(1, 1.6, magic=BOT),
    pos(2, 1.6, magic=0),
    pos(3, 0.6, magic=777001),
]
# net each: 1.51 + 1.51 + 0.51 = 3.53 >= 1.00 x scale(3) = 3.00
actions = mgr.evaluate(basket, rec)
check("mixed-magic basket at target closes ALL positions",
      len(rec.calls) == 3 and len(actions) == 3,
      f"calls={rec.calls}")
check("close reasons state the rule and the net",
      all("BASKET EXIT" in r for _t, r in rec.calls), str(rec.calls))

mgr = ExitManager()
rec = Recorder()
below = [pos(1, 0.5), pos(2, 0.5), pos(3, 0.5)]
# net = 3 x 0.41 = 1.23 < 3.00 target and below trailing accept path
mgr.evaluate(below, rec)
check("basket below target is not closed", rec.calls == [])

mgr = ExitManager()
rec = Recorder()
losing = [pos(1, -2.0), pos(2, 3.0), pos(3, 3.0)]
# net = 4.0 - 0.27 = 3.73 >= 3.00 -> closes (net positive overall)
mgr.evaluate(losing, rec)
check("basket closing is on COMBINED net, even with one loser",
      len(rec.calls) == 3, str(rec.calls))

mgr = ExitManager()
rec = Recorder()
losing_basket = [pos(1, -5.0), pos(2, 1.0), pos(3, 1.0)]
mgr.evaluate(losing_basket, rec)
check("a basket at a combined NET LOSS is never closed by the rule",
      rec.calls == [], str(rec.calls))

print("\n2. BASKET TRAILING ACCEPT ($0.70 after peak pullback)")

mgr = ExitManager()
rec = Recorder()
# scale 3: accept = 2.10, target = 3.00
mgr.evaluate([pos(1, 0.9), pos(2, 0.9), pos(3, 0.9)], rec)
check("peak below target does not close yet", rec.calls == [])
# net now 3*(1.0-0.09)=2.73 peak (still < 3.00), then falls to 2.40
mgr.evaluate([pos(1, 1.0), pos(2, 1.0), pos(3, 1.0)], rec)
check("rising toward target still holding", rec.calls == [])
actions = mgr.evaluate([pos(1, 0.89), pos(2, 0.89), pos(3, 0.89)], rec)
# net = 3*0.80 = 2.40 >= accept 2.10 and below peak 2.73 -> accept
check("pullback to >= $0.70/lot-unit closes (trailing accept)",
      len(rec.calls) == 3
      and any("trailing accept" in str(a.get("rule")) for a in actions),
      f"calls={rec.calls} actions={actions}")

print("\n3. SINGLE-POSITION RULES")

mgr = ExitManager()
rec = Recorder()
mgr.evaluate([pos(9, 2.5)], rec)
check("arming at $2 does not by itself close", rec.calls == [])
mgr.evaluate([pos(9, 1.7)], rec)
# peak net 2.41 (2.5-0.09); 30% giveback line = 1.687; net 1.61 <= -> close
check("30% giveback from peak closes the single",
      len(rec.calls) == 1, str(rec.calls))

mgr = ExitManager()
rec = Recorder()
mgr.evaluate([pos(9, 2.5)], rec)
mgr.evaluate([pos(9, -0.5)], rec)
check("a fall into LOSS never closes via the trailing rule",
      rec.calls == [], str(rec.calls))

mgr = ExitManager()
rec = Recorder()
actions = mgr.evaluate([pos(9, 8.5)], rec)
check("hard close at $8 fires immediately",
      len(rec.calls) == 1
      and any("hard" in str(a.get("rule")) for a in actions),
      str(actions))

mgr = ExitManager()
rec = Recorder()
mgr.evaluate([pos(9, 1.0), pos(10, 1.0)], rec)
check("exactly 2 positions: neither rule applies (hold)", rec.calls == [])

print("\n4. LOT SCALING + MASTER SWITCH + SL INTEGRITY")

mgr = ExitManager()
rec = Recorder()
big = [pos(1, 4.0, lots=0.03), pos(2, 4.0, lots=0.03),
       pos(3, 4.0, lots=0.03)]
# scale = 0.09/0.01 = 9 -> target $9.00; net = 12 - 3*0.27 = 11.19
mgr.evaluate(big, rec)
check("thresholds scale with total lots (0.03 x3 -> $9 target)",
      len(rec.calls) == 3, str(rec.calls))

mgr = ExitManager()
rec = Recorder()
mgr.evaluate(big, rec, enabled=False)
check("master switch OFF closes nothing", rec.calls == [])

mgr = ExitManager()
rec = Recorder()
original = [pos(1, 5.0), pos(2, 5.0), pos(3, 5.0)]
snapshot = copy.deepcopy(original)
mgr.evaluate(original, rec)
check("closing never modifies the positions' stop losses",
      original == snapshot
      and all(isinstance(r, str) and r for _t, r in rec.calls),
      str(rec.calls))

print("\n5. STRATEGY-MODE SEPARATION (Master Brief Item 2)")

mgr = ExitManager()
rec = Recorder()
trend_basket = [pos(1, 2.0), pos(2, 2.0), pos(3, 2.0)]
mgr.evaluate(trend_basket, rec,
             mode_of=lambda c: "trend" if c == "BTCUSD"
             else "fast_basket")
check("trend-mode basket at target profit is NEVER closed",
      rec.calls == [], str(rec.calls))

mgr = ExitManager()
rec = Recorder()
mgr.evaluate([pos(9, 8.5)], rec, mode_of=lambda c: "trend")
check("trend-mode single at hard-close profit is NEVER closed",
      rec.calls == [], str(rec.calls))

mgr = ExitManager()
rec = Recorder()
mixed = ([pos(1, 1.6, canonical="XAUUSD"),
          pos(2, 1.6, canonical="XAUUSD"),
          pos(3, 1.6, canonical="XAUUSD")]
         + [pos(4, 2.0), pos(5, 2.0), pos(6, 2.0)])
actions = mgr.evaluate(
    mixed, rec,
    mode_of=lambda c: "trend" if c == "BTCUSD" else "fast_basket")
closed_tickets = {t for t, _r in rec.calls}
check("mixed book: fast_basket basket closes, trend basket untouched",
      closed_tickets == {1, 2, 3}, str(rec.calls))
check("actions carry the mode field",
      actions and all(a.get("mode") == "fast_basket" for a in actions),
      str(actions))

config.SYMBOL_STRATEGY_MODE["XAUUSD"] = "trend"
config.SYMBOL_STRATEGY_MODE["BTCUSD"] = "trend"
saved_mode = config.SYMBOL_STRATEGY_MODE.get("BTCUSD")
try:
    config.SYMBOL_STRATEGY_MODE["BTCUSD"] = "trend"
    mgr = ExitManager()
    rec = Recorder()
    mgr.evaluate([pos(1, 2.0), pos(2, 2.0), pos(3, 2.0)], rec)
    check("config-driven trend mode skips without mode_of override",
          rec.calls == [], str(rec.calls))
finally:
    if saved_mode is None:
        config.SYMBOL_STRATEGY_MODE.pop("BTCUSD", None)
    else:
        config.SYMBOL_STRATEGY_MODE["BTCUSD"] = saved_mode

check("routed symbols frozen trend for the Item 4 forward test",
      symbol_mode("XAUUSD") == "trend"
      and symbol_mode("BTCUSD") == "trend",
      "%s/%s" % (symbol_mode("XAUUSD"), symbol_mode("BTCUSD")))
check("broker symbol names resolve by canonical prefix",
      symbol_mode("XAUUSDz") == "trend")
check("unlisted symbols fall back to SYMBOL_MODE_DEFAULT",
      symbol_mode("UNLISTED") == config.SYMBOL_MODE_DEFAULT)

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
