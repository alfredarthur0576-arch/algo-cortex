"""
Robustness proofs (2026-12-17): symbol spec cache sourced from
symbol_info (fixture spec differs from hard-coded config),
config fallback warning, magic single source of truth, and
login/server pin refusal in the demo proof.

Run: python tests/test_spec_cache.py
"""

import glob
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from execution import mt5_account, symbol_specs
from execution.contract import LiveTradingBlocked
from execution.mt5_backend import MT5Backend
from execution.practice_shared import position_risk_usd
from execution.risk_guard import _contract_for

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
    """symbol_info with contract 50 (config says 100) and NO
    tick_size/tick_value attributes (this build's shape)."""

    def __init__(self, contract=50.0):
        self.contract = contract

    def symbol_info(self, symbol):
        return SimpleNamespace(
            trade_contract_size=self.contract, point=0.001, digits=3,
            volume_min=0.01, volume_step=0.01, volume_max=200.0,
            trade_stops_level=0, trade_freeze_level=0, spread=20)


symbol_specs.clear_cache()
refreshed = symbol_specs.refresh_specs(
    FakeMT5(50.0), {"XAUUSD": "XAUUSDz"})
spec = symbol_specs.get_spec("XAUUSD")
check("cache sources contract from terminal (50, not config 100)",
      refreshed == ["XAUUSD"] and spec["contract"] == 50.0
      and spec["source"] == "terminal", str(spec))
check("tick_size derived from point; tick_value = contract x tick",
      spec["tick_size"] == 0.001
      and abs(spec["tick_value"] - 50.0 * 0.001) < 1e-12, str(spec))
check("risk_guard contract comes from cache",
      _contract_for("XAUUSD") == 50.0)
pos = {"ticket": 1, "canonical": "XAUUSD", "price_open": 3700.0,
       "sl": 3680.0, "volume": 0.01}
check("practice_shared risk uses cached contract (50 -> $10, not $20)",
      abs(position_risk_usd(pos) - 10.0) < 1e-9,
      str(position_risk_usd(pos)))

symbol_specs.clear_cache()
fb = symbol_specs.contract_for("XAUUSD")
check("fallback returns config contract after loud warning once",
      fb == 100.0 and "XAUUSD" in symbol_specs._WARNED, str(fb))

# Magic single source of truth.
from execution import mt5_backend

check("backend expected magic derives from config (single source)",
      mt5_backend.MT5_MAGIC_EXPECTED == int(config.MT5_MAGIC))
hits = []
for path in glob.glob(os.path.join(ROOT, "execution", "*.py")):
    with open(path, encoding="utf-8") as fh:
        if "20260001" in fh.read():
            hits.append(os.path.basename(path))
check("no duplicated magic literal anywhere in execution/",
      hits == [], str(hits))

# Login/server pin in the demo proof.
def fake_account(login, server="Exness-MT5Trial10"):
    return SimpleNamespace(
        login=login, server=server, currency="USD", balance=1000.0,
        equity=1000.0, leverage=500, name="Zero", trade_mode=0,
        trade_allowed=True, trade_expert=True)


class FakeTerminal:
    ACCOUNT_TRADE_MODE_DEMO = 0

    def __init__(self, login, server="Exness-MT5Trial10"):
        self._acc = fake_account(login, server)

    def account_info(self):
        return self._acc


old_login = getattr(config, "MT5_EXPECTED_LOGIN", None)
old_server = getattr(config, "MT5_EXPECTED_SERVER", None)
try:
    config.MT5_EXPECTED_LOGIN = 111
    config.MT5_EXPECTED_SERVER = "Exness-MT5Trial10"
    try:
        mt5_account._verify_demo(FakeTerminal(222))
        refused_login = False
    except LiveTradingBlocked as blocked:
        refused_login = blocked.code == "UNEXPECTED_LOGIN"
    check("demo proof refuses wrong login (fail-closed)",
          refused_login)
    ok_acc = mt5_account._verify_demo(FakeTerminal(111))
    check("demo proof accepts pinned login+server",
          ok_acc.login == 111 and ok_acc.server == "Exness-MT5Trial10")
    try:
        mt5_account._verify_demo(FakeTerminal(111, "OtherServer"))
        refused_server = False
    except LiveTradingBlocked as blocked:
        refused_server = blocked.code == "UNEXPECTED_SERVER"
    check("demo proof refuses wrong server (fail-closed)",
          refused_server)
finally:
    config.MT5_EXPECTED_LOGIN = old_login
    config.MT5_EXPECTED_SERVER = old_server

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
