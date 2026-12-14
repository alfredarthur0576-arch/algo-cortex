"""
MT5 backend spread-floor proofs (send-path diagnosis fix):

- BTCUSDz zero spread (permanent trial-feed bid==ask) now
  prices with BTCUSD_ASSUMED_SPREAD_FLOOR instead of refusing
  every BTC order forever; ceiling check still applies.
- Non-BTC zero spread still refuses SPREAD_UNKNOWN.
- Nonzero broker spread unchanged (source=broker).

Run: python tests/test_mt5_spread_floor.py
"""

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from execution.mt5_backend import ExecutionError, _pre_send_report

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


class FakeMT5:
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def account_info(self):
        return SimpleNamespace(margin_free=1000000.0, leverage=500,
                               margin_mode=2)

    def order_calc_margin(self, *args):
        return 10.0


class FakeAccount:
    leverage = 500

    def label(self):
        return "fake *****474"


def info(bid, ask, spread, point=0.01):
    return SimpleNamespace(
        bid=bid, ask=ask, spread=spread, point=point,
        trade_stops_level=0, trade_freeze_level=0,
        trade_contract_size=1.0, volume_min=0.01, volume_step=0.01,
        volume_max=200.0)


def request(canonical, stop, target):
    return SimpleNamespace(canonical=canonical, direction="BUY",
                           lots=0.01, stop_loss=stop,
                           take_profit=target)


saved_floor = getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0)
config.BTCUSD_ASSUMED_SPREAD_FLOOR = 5.0
try:
    mt5 = FakeMT5()
    account = FakeAccount()

    report = _pre_send_report(
        mt5, account, request("BTCUSD", 46000.0, 49000.0),
        info(47000.0, 47000.0, 0), {"pip": 1.0, "group": "crypto"},
        "BTCUSDz")
    check("BTC zero spread uses configured floor (500 pts @5.0/0.01)",
          report["spread_points"] == 500
          and report["spread_source"] == "assumed_floor_btc"
          and report["spread_pips"] == 5.0, str(report))

    raised = None
    try:
        _pre_send_report(
            mt5, account, request("XAUUSD", 3650.0, 3800.0),
            info(3700.0, 3700.02, 0, point=0.001),
            {"pip": 0.1, "group": "metals"}, "XAUUSDz")
    except ExecutionError as error:
        raised = error
    check("non-BTC zero spread still refuses SPREAD_UNKNOWN",
          raised is not None and raised.code == "SPREAD_UNKNOWN",
          str(raised))

    report2 = _pre_send_report(
        mt5, account, request("BTCUSD", 46000.0, 49000.0),
        info(46990.0, 47000.0, 250), {"pip": 1.0, "group": "crypto"},
        "BTCUSDz")
    check("nonzero broker spread unchanged (source=broker)",
          report2["spread_points"] == 250
          and report2["spread_source"] == "broker", str(report2))
finally:
    config.BTCUSD_ASSUMED_SPREAD_FLOOR = saved_floor

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
