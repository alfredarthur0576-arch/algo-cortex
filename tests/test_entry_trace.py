"""
Entry-trace payload proofs (read-only "Why no trade?" data):
per-symbol auto gates in order with first blocker, manual/
chat/lab path readiness, no orders placed by construction.

Run: python tests/test_entry_trace.py
"""

import os
import sys
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
import server as app_server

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


def fake_route(armed=True):
    route = types.SimpleNamespace()
    route.ledger = types.SimpleNamespace(state={"halted": False})

    def status():
        return {"armed": armed, "state": "ARMED" if armed else "OFF",
                "risk": {"loss_used": 0.0, "loss_limit": 27050.0,
                         "trades_today": 0, "consecutive_losses": 0,
                         "open_count": 0}}

    route.status = status
    route.is_armed = lambda: armed
    return route


def fake_scanner(results):
    return types.SimpleNamespace(results=results)


xau_signal = {
    "decision": "WAIT", "blocking_rule": "NO_SETUP",
    "reasons": ["Donchian C3 is long-only above the 200-bar SMA: "
                "last closed D1 close 3737.85400 is not above "
                "SMA200 4206.63453."],
    "entry_strategy": {
        "ok": False, "name": "donchian_c3",
        "reason": "Donchian C3 is long-only above the 200-bar SMA: "
                  "last closed D1 close 3737.85400 is not above "
                  "SMA200 4206.63453."},
    "filters": {},
}
btc_signal = {
    "decision": "SIGNAL", "blocking_rule": None, "reasons": [],
    "entry_strategy": {"ok": True, "name": "donchian_c3",
                       "reason": "Donchian C3 breakout."},
    "filters": {"pass": True, "blocked_by": [], "checks": []},
}

results = {
    "XAUUSD": {"signal": xau_signal},
    "BTCUSD": {"signal": btc_signal},
}

_saved_mt5_enabled = config.MT5_ENABLED
config.MT5_ENABLED = True  # as route.start() leaves it in-process
# This suite proves the legacy strategy-gate trace shape, so it
# pins the pre-practice configuration in-process (live config
# since 2026-12-14: C3 disabled, Practice Mode on). The
# practice trace shape is proven in tests/test_practice_mode.py.
_saved_practice = getattr(config, "PRACTICE_MODE_ENABLED", False)
_saved_c3 = getattr(config, "DONCHIAN_C3_ENABLED", True)
config.PRACTICE_MODE_ENABLED = False
config.DONCHIAN_C3_ENABLED = True
with mock.patch.object(app_server, "get_scanner",
                       lambda: fake_scanner(results)), \
        mock.patch("execution.mt5_autopilot.get_route",
                   lambda: fake_route(True)), \
        mock.patch("execution.selector.status",
                   lambda: {"current": "paper",
                            "backends": {"mt5": {
                                "demo_verified": True}}}):
    payload = app_server._entry_trace_payload()
config.MT5_ENABLED = _saved_mt5_enabled
config.PRACTICE_MODE_ENABLED = _saved_practice
config.DONCHIAN_C3_ENABLED = _saved_c3

check("payload carries both routed symbols",
      set(payload["symbols"]) == {"XAUUSD", "BTCUSD"},
      str(list(payload["symbols"])))

xau = payload["symbols"]["XAUUSD"]["auto"]
check("XAU first blocker is the strategy gate with SMA hint",
      xau["first_blocker"] is not None
      and "Strategy setup" in xau["first_blocker"]["name"]
      and "SMA" in xau["first_blocker"]["hint"],
      str(xau["first_blocker"]))
check("XAU auto not ready", xau["ready"] is False)

btc = payload["symbols"]["BTCUSD"]["auto"]
check("BTC all-gates-pass signal reads ready",
      btc["ready"] is True and btc["first_blocker"] is None,
      str(btc["first_blocker"]))

paths = payload["symbols"]["XAUUSD"]["paths"]
check("manual panel path reports paper backend honestly",
      paths["manual_panel"]["ready"] is False
      and "paper" in paths["manual_panel"]["reason"],
      str(paths["manual_panel"]))
check("chat path ready via confirmation-token manual gates",
      paths["chat"]["ready"] is True, str(paths["chat"]))
check("lab path disabled with reason",
      paths["lab"]["ready"] is False
      and "disabled" in paths["lab"]["reason"], str(paths["lab"]))

gate_names = [g["name"] for g in xau["gates"]]
check("auto gates are ordered strategy-first",
      gate_names[0].startswith("Strategy setup"),
      str(gate_names[:3]))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
