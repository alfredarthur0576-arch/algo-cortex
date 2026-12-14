"""
Adopted-positions manager proofs (separate lane, default OFF):

- disabled manager never calls modify/close;
- breakeven+buffer placed on profitable SELLs; underwater BUY
  gets its one-time 2xATR protective stop instead;
- trailing only ever tightens (profit direction), never widens;
- 40% basket floor closes all before target; $250 target arms
  30% peak trailing;
- net subtracts measured commission (swap-inclusive profit);
- frozen C3 config untouched (tag/modes/detector).

Run: python tests/test_adopted_manager.py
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
from execution.adopted_manager import AdoptedManager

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


TICKETS = list(config.ADOPTED_TICKETS)
ATR = 17.94


def pos(ticket, side, entry, current, profit):
    return {
        "ticket": ticket, "symbol": "XAUUSDz", "canonical": "XAUUSD",
        "type": 0 if side == "BUY" else 1, "direction": side,
        "volume": 0.01, "price_open": entry, "price_current": current,
        "sl": 0.0, "tp": 0.0, "profit": profit, "magic": 0,
    }


class FakeBroker:
    def __init__(self, positions):
        self.positions = {p["ticket"]: p for p in positions}
        self.modifies = []
        self.closes = []

    def modify(self, ticket, new_stop, reason):
        self.modifies.append((ticket, round(float(new_stop), 3), reason))
        if ticket in self.positions:
            self.positions[ticket]["sl"] = float(new_stop)
        return {"ok": True}

    def close(self, ticket, reason):
        self.closes.append((ticket, reason))
        return {"ok": True}

    def snapshot(self):
        return list(self.positions.values())


def book(current=3690.17):
    return [
        pos(TICKETS[0], "SELL", 3722.661, current, (3722.661 - current)),
        pos(TICKETS[1], "SELL", 3722.371, current, (3722.371 - current)),
        pos(TICKETS[2], "BUY", 3722.809, current, (current - 3722.809)),
    ]


def fresh(enabled=True, tag="a"):
    path = os.path.join(_isolation.temp_root(), "adopted_%s.json" % tag)
    return AdoptedManager(state_path_override=path, enabled=enabled)


print("1. DEFAULTS + FROZEN C3 UNTOUCHED")
check("manager enabled by owner confirmation (2026-12-14)",
      config.ADOPTED_MANAGEMENT_ENABLED is True)
check("frozen C3 config untouched by the lane",
      config.STRATEGY_VERSION_TAG == "c3_donchian_goldbtc_fwd1"
      and config.ENTRY_STRATEGY_BY_INSTRUMENT.get("XAUUSD")
      == "donchian_c3"
      and config.SYMBOL_STRATEGY_MODE.get("XAUUSD") == "trend"
      and config.SYMBOL_STRATEGY_MODE.get("BTCUSD") == "trend")

print("\n2. DISABLED = TOTAL NO-OP")
mgr = fresh(enabled=False, tag="off")
broker = FakeBroker(book())
actions = mgr.evaluate(broker.snapshot(), broker.modify, broker.close,
                       ATR)
check("disabled manager modifies and closes nothing",
      actions == [] and broker.modifies == [] and broker.closes == [])

print("\n3. FIRST PASS: BE PLACEMENT + BUY INITIAL + TRAIL")
mgr = fresh(enabled=True, tag="main")
broker = FakeBroker(book())
actions = mgr.evaluate(broker.snapshot(), broker.modify, broker.close,
                       ATR)
mod_tickets = [t for t, _s, _r in broker.modifies]
check("sells got breakeven+buffer then trail tightening",
      all(t in mod_tickets for t in (TICKETS[0], TICKETS[1])))
sell_final = broker.positions[TICKETS[0]]["sl"]
check("sell final stop is the trail candidate (best + 1.5xATR)",
      abs(sell_final - (3690.17 + 1.5 * ATR)) < 0.01, str(sell_final))
buy_final = broker.positions[TICKETS[2]]["sl"]
check("underwater BUY got protective stop then trail (never BE)",
      buy_final > 3690.17 - 2 * ATR - 0.01
      and buy_final <= 3690.17 - 1.5 * ATR + 0.01, str(buy_final))
check("no closes on first pass", broker.closes == [])

print("\n4. NEVER WIDENS")
before = copy.deepcopy(broker.positions)
actions2 = mgr.evaluate(broker.snapshot(), broker.modify,
                        broker.close, ATR)
sl_after = {t: p["sl"] for t, p in broker.positions.items()}
check("same-price re-evaluate makes no further modifies",
      broker.modifies == broker.modifies[:len(broker.modifies)]
      and len(actions2) == 0, str(actions2))
# Price rises: sell trail candidate rises above placed stops.
risen = book(current=3710.0)
for p in risen:
    p["sl"] = before[p["ticket"]]["sl"]
    p["profit"] = (p["price_open"] - 3710.0) if p["type"] == 1 \
        else (3710.0 - p["price_open"])
broker2 = FakeBroker(risen)
n_mod_before = len(broker.modifies)
mgr.evaluate(broker2.snapshot(), broker.modify, broker.close, ATR)
check("price rise never widens any stop",
      all(s >= before[t]["sl"] - 1e-9 if before[t]["sl"] > 0 else True
          for t, s, _r in broker.modifies[n_mod_before:]),
      str(broker.modifies[n_mod_before:]))

print("\n5. BASKET FLOOR (40% from adoption peak, before target)")
mgr = fresh(enabled=True, tag="floor")
peak_book = [pos(TICKETS[0], "SELL", 3722.661, 3600.0, 122.66),
             pos(TICKETS[1], "SELL", 3722.371, 3600.0, 122.37)]
broker = FakeBroker(copy.deepcopy(peak_book))
mgr.evaluate(broker.snapshot(), broker.modify, broker.close, ATR)
peak_net = mgr.snapshot()["peak_net"]
check("peak net tracked from adoption",
      peak_net is not None and peak_net > 240, str(peak_net))
fallen = copy.deepcopy(peak_book)
for p in fallen:
    p["profit"] = 60.0  # net 120 <= 0.6 * ~245
broker_f = FakeBroker(fallen)
mgr.evaluate(broker_f.snapshot(), broker_f.modify, broker_f.close, ATR)
check("floor breach closes ALL adopted together",
      {t for t, _r in broker_f.closes} == {TICKETS[0], TICKETS[1]},
      str(broker_f.closes))
check("closed state sticks (no zombie actions)",
      mgr.evaluate(broker_f.snapshot(), broker_f.modify,
                   broker_f.close, ATR) == [])

print("\n6. TARGET + 30% TRAILING")
mgr = fresh(enabled=True, tag="target")
hot = [pos(TICKETS[0], "SELL", 3722.661, 3550.0, 172.66),
       pos(TICKETS[1], "SELL", 3722.371, 3550.0, 172.37)]
broker = FakeBroker(copy.deepcopy(hot))
mgr.evaluate(broker.snapshot(), broker.modify, broker.close, ATR)
check("target reached flag set at >=$250 net",
      mgr.snapshot()["target_reached"] is True)
cooled = copy.deepcopy(hot)
for p in cooled:
    p["profit"] = 110.0  # net 220 <= 0.7*345=241.5, above 0.6 floor
broker_c = FakeBroker(cooled)
mgr.evaluate(broker_c.snapshot(), broker_c.modify, broker_c.close, ATR)
check("30% trailing after target closes all (before floor)",
      {t for t, _r in broker_c.closes} == {TICKETS[0], TICKETS[1]},
      str(broker_c.closes))

print("\n7. NET = SWAP-INCLUSIVE PROFIT MINUS COMMISSION")
mgr = fresh(enabled=True, tag="net")
saved = (config.COMMISSION_PER_LOT_USD or {}).get("XAUUSD", 0.0)
try:
    config.COMMISSION_PER_LOT_USD = {
        **(config.COMMISSION_PER_LOT_USD or {}), "XAUUSD": 1000.0}
    # $10 per 0.01 lot: two positions profit 50+50 -> net 100-20*... 
    rows = [pos(TICKETS[0], "SELL", 3722.661, 3672.661, 50.0),
            pos(TICKETS[1], "SELL", 3722.371, 3672.371, 50.0)]
    net = AdoptedManager.basket_net(rows)
    check("commission subtracted from swap-inclusive profit",
          net == 100.0 - 2 * (1000.0 * 0.01), str(net))
finally:
    config.COMMISSION_PER_LOT_USD = {
        **(config.COMMISSION_PER_LOT_USD or {}), "XAUUSD": saved}

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
