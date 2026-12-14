"""
Dashboard overlay/sync/events logic (read-only endpoints).

Run: python tests/test_dashboard_overlays.py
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

from analysis.events import detect_events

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


print("1. EVENT DETECTOR (pure)")

analysis = {
    "structure": {
        "bos": {"type": "BOS", "direction": "BULLISH", "level": 47500.0},
        "choch": None,
    },
    "timeframes": {"M15": {"trigger_patterns": [
        {"name": "HAMMER", "bias": "BULLISH"}]}},
}
view = {
    "bias": "bullish", "grade": "B",
    "confluence": {"components": {"pattern": {"points": 2}}},
}

events, state = detect_events("BTCUSD", analysis, view, {})
kinds = [e["kind"] for e in events]
check("first sighting emits structure break + pattern at level",
      "structure_break" in kinds and "pattern_at_level" in kinds,
      str(kinds))
check("no grade/bias change against an empty previous",
      "grade_change" not in kinds and "bias_change" not in kinds,
      str(kinds))

events2, state2 = detect_events("BTCUSD", analysis, view, state)
check("identical snapshot emits nothing new", events2 == [],
      str(events2))

view_b = dict(view, grade="A", bias="bearish")
events3, _state3 = detect_events("BTCUSD", analysis, view_b, state)
kinds3 = [e["kind"] for e in events3]
check("grade and bias changes are detected",
      "grade_change" in kinds3 and "bias_change" in kinds3, str(kinds3))

print("\n2. SYNC STATUS (mocked book)")

import server as app_server


def _fake_route(armed, bot_tickets):
    route = types.SimpleNamespace()
    route.is_armed = lambda: armed

    def _status():
        return {"risk": {
            "balance": 10000.0,
            "bot_positions": [{"ticket": t} for t in bot_tickets],
        }}

    route.status = _status
    return route


def _book(positions, trade_mode=0, balance=10000.0):
    return {
        "ok": True,
        "account": {
            "login": 81753474, "server": "Exness-MT5Trial10",
            "trade_mode": trade_mode, "balance": balance,
            "equity": balance, "margin_free": 9000.0,
        },
        "positions": positions,
        # Fresh ticks on both symbols: a stale XAU tick is a real
        # RED on weekdays (market open), which made this fixture
        # calendar-dependent. Fresh ages keep the state assertions
        # deterministic on any weekday.
        "ticks": {"BTCUSD": {"age_seconds": 1.0},
                  "XAUUSD": {"age_seconds": 1.0}},
    }


def _pos(ticket, magic):
    return {"ticket": ticket, "magic": magic, "symbol": "BTCUSDz"}


# Route OFF: amber info mode even though the book is readable.
with mock.patch.object(app_server, "_mt5_readonly_book",
                       lambda: _book([_pos(1, 0)])):
    with mock.patch("execution.mt5_autopilot.get_route",
                    lambda: _fake_route(False, [])):
        s = app_server._sync_status()
check("route OFF is amber, not red",
      s["state"] == "amber" and "Route OFF" in s["message"], str(s)[:200])
check("manual (non-bot) positions are counted separately",
      s["mt5"]["manual_positions"] == 1
      and s["mt5"]["bot_positions"] == 0, str(s["mt5"]))

# Armed + matching bot book: green.
with mock.patch.object(app_server, "_mt5_readonly_book",
                       lambda: _book([_pos(7, 20260001)])):
    with mock.patch("execution.mt5_autopilot.get_route",
                    lambda: _fake_route(True, [7])):
        s = app_server._sync_status()
check("armed with a matching bot book is green",
      s["state"] == "green", str(s)[:200])

# Armed + mismatch: red with both ticket sets named.
with mock.patch.object(app_server, "_mt5_readonly_book",
                       lambda: _book([_pos(7, 20260001),
                                      _pos(8, 20260001)])):
    with mock.patch("execution.mt5_autopilot.get_route",
                    lambda: _fake_route(True, [7])):
        s = app_server._sync_status()
check("armed with a broker/ledger mismatch is red",
      s["state"] == "red" and "differ" in s["message"], str(s)[:300])

# Non-demo terminal: red regardless of mode.
with mock.patch.object(app_server, "_mt5_readonly_book",
                       lambda: _book([], trade_mode=2)):
    with mock.patch("execution.mt5_autopilot.get_route",
                    lambda: _fake_route(False, [])):
        s = app_server._sync_status()
check("non-demo account is red",
      s["state"] == "red" and "NOT demo" in s["message"], str(s)[:200])

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
