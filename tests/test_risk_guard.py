"""
Risk guard phase 1 proofs (owner instruction 2026-12-16):
emergency stop sweep (any magic incl. manual 0; positions that
already have a stop are never touched), per-order risk card,
hard per-trade max loss 1.5% of the $2,000 virtual basis ($30),
today's five MiG orders regression, and MT5Backend post-fill
SL/TP verification against a fake broker.

Run: python tests/test_risk_guard.py
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from unittest import mock

import execution.mt5_account as mt5_account
from execution import risk_guard
from execution.mt5_backend import MT5Backend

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


risk_guard.reset_for_tests()

# ---- 1. Emergency sweep: magic 0 BUY with no stop -------------------

calls = []
alerts = []


def fake_modify(ticket, stop, reason):
    calls.append((ticket, stop, reason))
    return SimpleNamespace(ok=True)


manual_buy = {
    "ticket": 676256123, "symbol": "XAUUSDz", "magic": 0,
    "type": 0, "volume": 0.01, "price_open": 3678.089,
    "price_current": 3673.068, "sl": 0.0, "tp": 0.0,
}
actions = risk_guard.sweep_emergency_stops(
    [manual_buy], {"XAUUSD": 17.0}, modify_fn=fake_modify,
    alert_fn=lambda a: alerts.append(a), now=1000.0)
expected_stop = 3673.068 - 1.5 * 17.0
check("magic-0 BUY without SL gets a broker stop at current-1.5xATR",
      len(actions) == 1 and actions[0]["ok"] is True
      and abs(actions[0]["new_stop"] - expected_stop) < 1e-9
      and calls and abs(calls[0][1] - expected_stop) < 1e-9,
      str((actions, calls)))
check("emergency placement alerts exactly once",
      len(alerts) == 1 and alerts[0]["ticket"] == 676256123,
      str(alerts))

# ---- 2. SELL with a non-bot magic, no stop --------------------------

calls.clear()
alerts.clear()
manual_sell = {
    "ticket": 9001, "symbol": "XAUUSDz", "magic": 777002,
    "type": 1, "volume": 0.01, "price_open": 3700.0,
    "price_current": 3690.0, "sl": 0.0, "tp": 3710.0,
}
actions = risk_guard.sweep_emergency_stops(
    [manual_sell], {"XAUUSD": 20.0}, modify_fn=fake_modify,
    alert_fn=lambda a: alerts.append(a), now=2000.0)
check("SELL without SL gets stop above current (current+1.5xATR)",
      len(actions) == 1 and actions[0]["ok"] is True
      and abs(actions[0]["new_stop"] - (3690.0 + 30.0)) < 1e-9,
      str(actions))

# ---- 3. Position that already has a stop: never touched -------------

calls.clear()
alerts.clear()
protected = {
    "ticket": 9002, "symbol": "XAUUSDz", "magic": 20260001,
    "type": 0, "volume": 0.01, "price_open": 3686.969,
    "price_current": 3680.0, "sl": 3661.276, "tp": 3721.032,
}
actions = risk_guard.sweep_emergency_stops(
    [protected], {"XAUUSD": 17.0}, modify_fn=fake_modify,
    alert_fn=lambda a: alerts.append(a), now=3000.0)
check("position WITH a broker stop is untouched (no call, no action)",
      actions == [] and calls == [] and alerts == [],
      str((actions, calls)))

# ---- 4. No ATR -> skipped, nothing sent ------------------------------

calls.clear()
actions = risk_guard.sweep_emergency_stops(
    [manual_buy], {"XAUUSD": 0}, modify_fn=fake_modify,
    alert_fn=lambda a: alerts.append(a), now=4000.0)
check("missing ATR skips placement (no broker call)",
      len(actions) == 1 and actions[0]["ok"] is False
      and actions[0].get("skipped") is True and calls == [],
      str(actions))

# ---- 5. Modify failure: action recorded ok=False, cooldown ----------

calls.clear()


def failing_modify(ticket, stop, reason):
    calls.append((ticket, stop, reason))
    return SimpleNamespace(ok=False)


actions = risk_guard.sweep_emergency_stops(
    [manual_buy], {"XAUUSD": 17.0}, modify_fn=failing_modify,
    alert_fn=lambda a: None, now=5000.0)
check("failed modify is recorded ok=False",
      len(actions) == 1 and actions[0]["ok"] is False, str(actions))
actions2 = risk_guard.sweep_emergency_stops(
    [manual_buy], {"XAUUSD": 17.0}, modify_fn=failing_modify,
    alert_fn=lambda a: None, now=5005.0)
check("failed modify is rate-limited (no hammer retry within 20s)",
      actions2 == [] and len(calls) == 1, str((actions2, calls)))

# ---- 6. Risk card + hard per-trade cap boundary ----------------------

card = risk_guard.build_risk_card(
    "XAUUSD", "BUY", 0.01, 3700.0, 3670.0, 3760.0, contract=100.0,
    shared_counts={"open": 1, "max_open": 3, "today": 3,
                   "max_daily": 10, "open_risk_usd": 12.50,
                   "risk_cap_usd": 40.0})
check("risk card: $30.00 stop risk = 1.50% virtual, at cap -> allowed",
      card["allowed"] is True
      and abs(card["stop_risk_usd"] - 30.00) < 1e-9
      and abs(card["stop_risk_pct_virtual"] - 1.5) < 1e-9, str(card))
check("risk card: combined incl. + shared room shown",
      abs(card["combined_open_risk_incl_usd"] - 42.50) < 1e-9
      and abs(card["shared"]["risk_room_after_usd"]
              - (40.0 - 12.50 - 30.00)) < 1e-9, str(card))

card_over = risk_guard.build_risk_card(
    "XAUUSD", "BUY", 0.01, 3700.0, 3669.99, 3760.0, contract=100.0)
check("risk card: $30.01 stop risk REFUSED with exact reason",
      card_over["allowed"] is False
      and "$30.01" in card_over["refusal_reason"]
      and "1.50%" in card_over["refusal_reason"]
      and "$30.00" in card_over["refusal_reason"],
      str(card_over))

before = risk_guard.status()["max_loss_binds"]
risk_guard.record_refusal(card_over)
check("cap binds are counted and persist in status",
      risk_guard.status()["max_loss_binds"] == before + 1,
      str(risk_guard.status()))

# ---- 7. Today's five MiG orders: none would have been refused -------

today_orders = [
    # ticket, direction, entry, broker SL (2026-12-16 ledger/deals)
    (675885759, "SELL", 3695.44, 3719.1382105555076),
    (676061178, "BUY", 3700.717, 3676.4823759116084),
    (676231827, "BUY", 3686.969, 3661.2764919169554),
    (676387855, "BUY", 3687.974, 3662.389),
    (676464640, "BUY", 3689.634, 3664.208),
]
all_allowed = True
for ticket, direction, entry, stop in today_orders:
    c = risk_guard.build_risk_card(
        "XAUUSD", direction, 0.01, entry, stop, contract=100.0)
    print("    today %d %s risk $%.2f (%.3f%%) allowed=%s"
          % (ticket, direction, c["stop_risk_usd"],
             c["stop_risk_pct_virtual"], c["allowed"]))
    all_allowed = all_allowed and c["allowed"] is True \
        and c["stop_risk_usd"] <= 30.00 + 1e-9
check("all 5 of today's MiG orders pass the $30 virtual cap",
      all_allowed)

# ---- 8. Post-fill verification against a fake broker ----------------

fake_account = SimpleNamespace(leverage=500, label=lambda: "fake *****474")
backend = MT5Backend()


class FakePosition:
    def __init__(self, sl=0.0, tp=0.0):
        self.ticket = 555001
        self.type = 0
        self.symbol = "XAUUSDz"
        self.volume = 0.01
        self.price_open = 3700.0
        self.price_current = 3700.0
        self.sl = sl
        self.tp = tp
        self.magic = 20260001
        self.profit = 0.0
        self.time = 1000.0
        self.comment = "AC:deadbeef"


class FakeMT5:
    TRADE_ACTION_SLTP = 2

    def __init__(self, position, applies_sltp=True):
        self.position = position
        self.applies_sltp = applies_sltp
        self.sent = []

    def positions_get(self):
        return [self.position]

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=3699.98, ask=3700.0)

    def symbol_info(self, symbol):
        return SimpleNamespace(point=0.001, trade_stops_level=0)

    def order_send(self, request):
        self.sent.append(dict(request))
        if self.applies_sltp and request.get("action") == 2:
            self.position.sl = float(request["sl"])
            self.position.tp = float(request["tp"])
        return SimpleNamespace(retcode=10009, comment="Done")

    def history_deals_get(self, *args, **kwargs):
        return []


request = SimpleNamespace(direction="BUY", stop_loss=3670.0,
                          take_profit=3760.0, lots=0.01)

with mock.patch.object(mt5_account, "verify_demo_at_send",
                       return_value=fake_account):
    # Broker holds nothing after fill; one SLTP retry fixes it.
    pos = FakePosition(sl=0.0, tp=0.0)
    fake = FakeMT5(pos, applies_sltp=True)
    keep, fresh, detail = backend._post_fill_guard(
        fake, request, "XAUUSDz", pos.ticket)
    check("post-fill: missing SL/TP repaired by one retry, kept",
          keep is True and pos.sl == 3670.0 and pos.tp == 3760.0
          and len(fake.sent) == 1, str((keep, detail, fake.sent)))

    # Broker already holds SL+TP: no retry traffic at all.
    pos2 = FakePosition(sl=3670.0, tp=3760.0)
    fake2 = FakeMT5(pos2, applies_sltp=True)
    keep2, fresh2, detail2 = backend._post_fill_guard(
        fake2, request, "XAUUSDz", pos2.ticket)
    check("post-fill: broker already holds SL+TP -> kept, nothing sent",
          keep2 is True and fake2.sent == [], str((keep2, detail2)))

    # Retry cannot verify: caller must close (keep=False).
    pos3 = FakePosition(sl=0.0, tp=3760.0)
    fake3 = FakeMT5(pos3, applies_sltp=False)
    keep3, fresh3, detail3 = backend._post_fill_guard(
        fake3, request, "XAUUSDz", pos3.ticket)
    check("post-fill: unverifiable SL/TP -> keep=False (close now)",
          keep3 is False and len(fake3.sent) == 1, str((keep3, detail3)))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
