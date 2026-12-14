"""
MT5Backend.modify_stop proofs (adopted lane): SLTP action via
order_send (this build has no position_modify), read-back
verification, never-widen refusal. Fake terminal throughout.

Run: python tests/test_mt5_modify.py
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


class FakePosition:
    def __init__(self, ticket=664687778, ptype=1, sl=0.0, tp=0.0):
        self.ticket = ticket
        self.type = ptype
        self.symbol = "XAUUSDz"
        self.volume = 0.01
        self.price_open = 3722.661
        self.price_current = 3694.0
        self.sl = sl
        self.tp = tp
        self.profit = 28.0
        self.magic = 0


class FakeMT5:
    TRADE_ACTION_SLTP = 2
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def __init__(self, position):
        self.position = position
        self.sent = []

    def positions_get(self):
        return [self.position]

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=3694.0, ask=3694.02)

    def symbol_info(self, symbol):
        return SimpleNamespace(point=0.001, trade_stops_level=0,
                               trade_freeze_level=0)

    def order_send(self, request):
        self.sent.append(dict(request))
        if request.get("action") == 2:
            self.position.sl = float(request["sl"])
            self.position.tp = float(request["tp"])
        return SimpleNamespace(retcode=10009, comment="Done")

    # Deliberately NO position_modify attribute: this build
    # does not provide one (proven live 2026-12-14).


fake_account = SimpleNamespace(leverage=500, label=lambda: "fake *****474")
backend = MT5Backend()

with mock.patch.object(mt5_account, "demo_account",
                       return_value=fake_account), \
        mock.patch.object(mt5_account, "verify_demo_at_send",
                          return_value=fake_account):
    # SELL breakeven placement via SLTP order_send.
    pos = FakePosition()
    fake = FakeMT5(pos)
    with mock.patch.object(MT5Backend, "_mt5", lambda self: fake):
        res = backend.modify_stop(pos.ticket, 3720.161,
                                  reason="breakeven+buffer stop")
    check("BE stop placed via SLTP order_send and verified",
          res.ok is True and fake.sent
          and fake.sent[0]["action"] == 2
          and abs(pos.sl - 3720.161) < 1e-9, str(res))

    # Widening a SELL stop (upwards) is refused, nothing sent.
    # (All calls stay inside the fake-terminal patch: previously
    # res2-res4 ran against the real _mt5(), so the widen/remove
    # checks passed for the wrong reason and tightening failed.)
    with mock.patch.object(MT5Backend, "_mt5", lambda self: fake):
        fake.sent.clear()
        res2 = backend.modify_stop(pos.ticket, 3730.0,
                                   reason="widen attempt")
        check("widening a SELL stop is refused, nothing sent",
              res2.ok is False and fake.sent == [], str(res2))

        # Removing a stop is refused.
        res3 = backend.modify_stop(pos.ticket, 0.0, reason="remove")
        check("removing a stop is refused",
              res3.ok is False and fake.sent == [], str(res3))

        # Tightening further works (profit direction only).
        res4 = backend.modify_stop(pos.ticket, 3715.0, reason="trail")
        check("profit-direction tightening accepted",
              res4.ok is True and abs(pos.sl - 3715.0) < 1e-9, str(res4))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
