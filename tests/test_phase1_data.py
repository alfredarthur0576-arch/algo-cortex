"""
Phase 1 data layer: tick logger, candle append, calendar 2027,
startup demo gate, BTC spread floor.

Run: python tests/test_phase1_data.py
"""

import gzip
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from data import calendar as cal
from data import history as hist
from data import tick_logger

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


def section(title):
    print()
    print(title)
    print("-" * len(title))


# ============================================================
# 1. TICK LOGGER
# ============================================================

section("1. TICK LOGGER (change-or-1s, daily gzip, anomalies)")

with tempfile.TemporaryDirectory() as tmp:
    logger = tick_logger.TickLogger(
        symbols=["BTCUSD"], root=tmp, snapshot_seconds=1.0)

    t0 = 1797075000.0
    q1 = {"bid": 47000.0, "ask": 47000.2, "symbol": "BTCUSDz",
          "spread_points": 20, "spread_trustworthy": True,
          "time_msc": int(t0 * 1000)}

    check("first quote is written", logger.record("BTCUSD", q1, now=t0))
    check("same quote inside the snapshot interval is skipped",
          not logger.record("BTCUSD", q1, now=t0 + 0.5))
    check("same quote after 1s is written as a snapshot",
          logger.record("BTCUSD", q1, now=t0 + 1.5))

    q_zero = dict(q1, bid=47000.2, ask=47000.2, spread_points=0,
                  spread_trustworthy=False, time_msc=int((t0 + 2) * 1000))
    check("a changed (zero-spread) quote is written immediately",
          logger.record("BTCUSD", q_zero, now=t0 + 2.0))
    check("zero spread is counted as an anomaly", logger.anomalies == 1,
          str(logger.anomalies))

    logger.flush()
    logger.close()

    day = datetime.fromtimestamp(t0, timezone.utc).strftime("%Y-%m-%d")
    path = Path(tmp) / "BTCUSD" / f"{day}.csv.gz"
    check("daily gzip file exists", path.exists(), str(path))

    with gzip.open(path, "rt", encoding="utf-8") as handle:
        lines = handle.read().strip().splitlines()

    check("header + 3 rows (first, snapshot, zero-spread)",
          len(lines) == 4, str(len(lines)))
    check("zero-spread row is flagged",
          "zero_spread" in lines[-1], lines[-1] if lines else "")
    check("assumed BTC spread floor recorded on the anomaly row",
          str(config.BTCUSD_ASSUMED_SPREAD_FLOOR) in lines[-1],
          lines[-1] if lines else "")

section("2. EFFECTIVE SPREAD (floor only when untrustworthy)")

bad_quote = {"bid": 100.0, "ask": 100.0, "spread_trustworthy": False}
good_quote = {"bid": 100.0, "ask": 100.5, "spread_trustworthy": True}

check("BTC zero-spread quote costs the configured floor",
      tick_logger.effective_spread_price(bad_quote, "BTCUSD")
      == config.BTCUSD_ASSUMED_SPREAD_FLOOR)
check("a trustworthy quote costs its real spread",
      tick_logger.effective_spread_price(good_quote, "BTCUSD") == 0.5)
check("the floor does not apply to XAUUSD",
      tick_logger.effective_spread_price(bad_quote, "XAUUSD") == 0.0)

section("3. CANDLES APPEND (the scanner's fast path)")

with tempfile.TemporaryDirectory() as tmp:
    root = str(Path(tmp) / "hist")
    rows1 = [{"time": 1000 + i * 60, "open": 1.0, "high": 2.0,
              "low": 0.5, "close": 1.5, "volume": 10, "spread": 3}
             for i in range(3)]
    check("append to a new series writes all rows",
          hist.append_rows("BTCUSD", "M1", rows1, root=root) == 3)

    rows2 = [{"time": 1000 + i * 60, "open": 1.0, "high": 2.0,
              "low": 0.5, "close": 1.5, "volume": 10, "spread": 3}
             for i in range(3, 5)]
    check("append of strictly-newer rows adds 2",
          hist.append_rows("BTCUSD", "M1", rows2, root=root) == 2)

    stored = hist.read_rows("BTCUSD", "M1", root=root)
    check("stored series is complete and ordered",
          [r["time"] for r in stored]
          == [1000, 1060, 1120, 1180, 1240],
          str([r["time"] for r in stored]))

section("4. CALENDAR 2027 (official Fed + BLS dates)")

coverage = cal.fomc_coverage(datetime(2026, 12, 12, tzinfo=timezone.utc))
check("FOMC coverage is no longer expired",
      coverage["state"] == "ok", str(coverage.get("warning")))
check("last known FOMC is the Nov 2027 decision",
      str(coverage["last_known"]).startswith("2027-11-17"),
      str(coverage["last_known"]))

jan_2027 = cal._schedule(2027, 1)
by_name = {e["name"]: e["at"] for e in jan_2027}
check("NFP Jan 2027 is the official Jan 8 (not first-Friday Jan 1)",
      by_name["Non-Farm Payrolls"].day == 8
      and by_name["Non-Farm Payrolls"].month == 1,
      str(by_name.get("Non-Farm Payrolls")))
check("CPI Jan 2027 is the official Jan 13",
      by_name["CPI"].day == 13, str(by_name.get("CPI")))
check("FOMC Jan 2027 decision is Jan 27",
      by_name["FOMC Rate Decision"].day == 27,
      str(by_name.get("FOMC Rate Decision")))

oct_2027 = {e["name"]: e["at"] for e in cal._schedule(2027, 10)}
check("NFP Oct 2027 is the official Oct 8 (2nd Friday)",
      oct_2027["Non-Farm Payrolls"].day == 8,
      str(oct_2027.get("Non-Farm Payrolls")))

section("5. EVENTS.YAML OVERRIDES")

with tempfile.TemporaryDirectory() as tmp:
    events_path = Path(tmp) / "events.yaml"
    events_path.write_text(
        "events:\n"
        "  - name: CPI\n"
        "    at: \"2027-01-13T12:30:00Z\"\n"
        "    remove: true\n"
        "  - name: Custom Event\n"
        "    at: \"2027-01-20T15:00:00Z\"\n",
        encoding="utf-8")

    original = cal.EVENTS_PATH
    cal.EVENTS_PATH = str(events_path)
    cal._yaml_cache["mtime"] = None

    try:
        window = cal.upcoming(
            datetime(2027, 1, 1, tzinfo=timezone.utc), days_ahead=40)
        names = [e["name"] for e in window]
        check("remove:true deletes the derived CPI",
              "CPI" not in names, str(names))
        check("a custom override event is added",
              "Custom Event" in names, str(names))
    finally:
        cal.EVENTS_PATH = original
        cal._yaml_cache["mtime"] = None

section("6. STARTUP DEMO GATE")

import run as app_run
from execution import mt5_account


class _FakeProof:
    login = 123
    server = "Exness-MT5Trial10"


class _Blocked(Exception):
    # Mirrors execution.contract.LiveTradingBlocked's surface the
    # gate actually reads: .code, and str() for the reason.
    def __init__(self, code):
        super().__init__(f"blocked:{code}")
        self.code = code


with mock.patch.object(mt5_account, "demo_account",
                       lambda: _FakeProof()):
    check("a verified demo account lets startup proceed",
          app_run.verify_startup_demo_account() is True)

with mock.patch.object(
        mt5_account, "demo_account",
        side_effect=mt5_account.LiveTradingBlocked(
            "This is a LIVE account", code="NOT_DEMO")):
    check("a live account refuses startup",
          app_run.verify_startup_demo_account() is False)

with mock.patch.object(
        mt5_account, "demo_account",
        side_effect=mt5_account.LiveTradingBlocked(
            "Could not connect", code="NO_CONNECTION")):
    check("no terminal warns but lets paper/dashboard startup proceed",
          app_run.verify_startup_demo_account() is True)

check("LIVE_TRADING is False in shipped config",
      config.LIVE_TRADING is False, str(config.LIVE_TRADING))

section("7. MIG CHAT (per-symbol why / spread / week)")

from mig import chat as mig_chat

_snapshot = {
    "engine_up": True,
    "entries_enabled": True,
    "prices": {"BTCUSD": 47700.0, "XAUUSD": 3731.9},
    "decisions": {
        "BTCUSD": {
            "decision": "SIGNAL", "direction": "BUY",
            "regime": {"regime": "TRENDING"},
            "reasons": ["EMA 20/50 crossed up on closed M15"],
            "blocking_rule": None,
        },
        "XAUUSD": {
            "decision": "WAIT", "direction": None,
            "regime": {"regime": "RANGING"},
            "reasons": [], "blocking_rule": "SESSION_FILTER",
            "gate_class": "SAFETY",
            "reason": "trading session refused: market closed",
        },
    },
    "open_positions": [{
        "ticket": 555, "canonical": "BTCUSD", "direction": "BUY",
        "lots": 0.01, "entry": 47700.0, "current": 47710.0,
        "stop_loss": 47400.0, "take_profit": 48300.0,
    }],
    "spread": {
        "BTCUSD": {"spread_points": 0, "spread_trustworthy": False},
        "XAUUSD": {"spread_points": 20, "spread_trustworthy": True},
    },
    "tick_logger": {"rows_written": 120, "anomalies": 118},
    "week": {"closed": 3, "wins": 1, "losses": 2, "net": -12.5},
}

_reply = mig_chat.respond("why did you take that BTC buy", _snapshot)
check("why-trade names the BTC position and its stop/target",
      "47700.00" in _reply["say"] and "47400.00" in _reply["say"],
      _reply["say"])
check("why-trade cites the engine's reason",
      "crossed up" in _reply["say"], _reply["say"])

_reply = mig_chat.respond("why are you not trading gold", _snapshot)
check("why-not-gold names the blocking gate",
      "SESSION_FILTER" in _reply["say"], _reply["say"])

_reply = mig_chat.respond("what is the spread doing", _snapshot)
check("spread answer flags untrusted BTC and anomaly count",
      "UNTRUSTED" in _reply["say"] and "118" in _reply["say"],
      _reply["say"])

_reply = mig_chat.respond("how did you do this week", _snapshot)
check("week answer reports the in-memory book",
      "3 closed" in _reply["say"] and "-12.50" in _reply["say"],
      _reply["say"])

_reply = mig_chat.respond("hi mig", _snapshot)
check("greeting answers as MiG",
      _reply["say"] == "Hello, I'm here.", _reply["say"])


section("8. SYMBOL VIEW (bias / grade / confluence, Items B+F)")

from analysis.view import build_view

def _fake_analysis(**over):
    base = {
        "canonical": "BTCUSD",
        "overall": {"timeframe_bias": {
            "D1": {"bias": "BULLISH"}, "H4": {"bias": "BULLISH"},
            "H1": {"bias": "NEUTRAL"}}},
        "timeframes": {"M15": {
            "indicators": {"atr": {"value": 100.0}},
            "patterns": [{"name": "HAMMER", "bias": "BULLISH"}],
        }},
        "key_levels": {"support": {"distance": -25.0}},
        "regime": {"regime": "TRENDING", "direction": "UP"},
        "quote": {"bid": 47000.0, "ask": 47001.0,
                  "spread_trustworthy": True},
    }
    base.update(over)
    return base


_view = build_view(_fake_analysis())
check("aligned higher timeframes give a bullish bias",
      _view["bias"] == "bullish" and _view["alignment"] == 0.8,
      str(_view))
check("aligned trend scores 2", _view["confluence"]["components"]["trend"]["points"] == 2)
check("nearby support scores 2",
      _view["confluence"]["components"]["level"]["points"] == 2)
check("aligned pattern scores 1 until the level-trigger rule lands (Item E)",
      _view["confluence"]["components"]["pattern"]["points"] == 1)
check("grade A at score >= 8", _view["grade"] == "A"
      and _view["confluence"]["score"] >= 8, str(_view["confluence"]))
check("analysis alone never claims tradeable",
      _view["tradeable_now"] is False
      and "no gate verdict" in _view["tradeable_reason"])

_view_dec = build_view(_fake_analysis(), {"ok": True})
check("a passing verdict makes it tradeable_now",
      _view_dec["tradeable_now"] is True)
_view_ref = build_view(_fake_analysis(),
                       {"ok": False, "blocking_rule": "SESSION_FILTER"})
check("a refused verdict names the rule",
      _view_ref["tradeable_now"] is False
      and "SESSION_FILTER" in _view_ref["tradeable_reason"])

_flat = build_view(_fake_analysis(overall={"timeframe_bias": {}}))
check("no higher-timeframe read is neutral bias",
      _flat["bias"] == "neutral" and _flat["alignment"] == 0.0)

_untrust = _fake_analysis(
    quote={"bid": 47000.0, "ask": 47000.0, "spread_trustworthy": False})
_view_untrust = build_view(_untrust)
check("BTC cost component uses the assumed floor, not free",
      _view_untrust["confluence"]["components"]["costs"]["points"] == 2
      and "0.050" in _view_untrust["confluence"]["components"]["costs"]["detail"],
      str(_view_untrust["confluence"]["components"]["costs"]))


section("9. ATR TRIGGER PATTERNS (Item E)")

from patterns.triggers import detect_trigger_patterns


def _flat(n=30, price=100.0):
    return [{
        "time": 1700000000 + i * 900, "open": price,
        "high": price + 0.5, "low": price - 0.5, "close": price,
        "volume": 10, "spread": 1,
    } for i in range(n)]


def _names(bars):
    return {p["name"] for p in detect_trigger_patterns(bars)}


_hammer = _flat() + [{
    "time": 1700000000 + 30 * 900, "open": 100.0, "high": 100.5,
    "low": 98.0, "close": 100.4, "volume": 10, "spread": 1}]
check("hammer detected with ATR range filter",
      "HAMMER" in _names(_hammer), str(_names(_hammer)))

_doji = _flat() + [{
    "time": 1700000000 + 30 * 900, "open": 100.0, "high": 101.0,
    "low": 99.0, "close": 100.05, "volume": 10, "spread": 1}]
check("doji detected", "DOJI" in _names(_doji), str(_names(_doji)))

_inside = _flat() + [
    {"time": 1700000000 + 30 * 900, "open": 100.0, "high": 102.0,
     "low": 98.0, "close": 100.0, "volume": 10, "spread": 1},
    {"time": 1700000000 + 31 * 900, "open": 100.0, "high": 101.0,
     "low": 99.0, "close": 100.2, "volume": 10, "spread": 1},
]
check("inside bar detected", "INSIDE BAR" in _names(_inside),
      str(_names(_inside)))

_engulf = _flat() + [
    {"time": 1700000000 + 30 * 900, "open": 101.0, "high": 101.2,
     "low": 99.8, "close": 100.0, "volume": 10, "spread": 1},
    {"time": 1700000000 + 31 * 900, "open": 99.9, "high": 101.8,
     "low": 99.7, "close": 101.5, "volume": 10, "spread": 1},
]
check("bullish engulfing detected", "ENGULFING" in _names(_engulf),
      str(_names(_engulf)))

_tiny = _flat() + [{
    "time": 1700000000 + 30 * 900, "open": 100.0, "high": 100.1,
    "low": 99.9, "close": 100.01, "volume": 10, "spread": 1}]
check("a sub-0.5ATR range bar fires no ATR-gated trigger "
      "(inside bar has no ATR minimum by design)",
      _names(_tiny) <= {"INSIDE BAR"}, str(_names(_tiny)))

_trig_analysis = _fake_analysis()
_trig_analysis["timeframes"]["M15"]["trigger_patterns"] = [
    {"name": "HAMMER", "bias": "BULLISH", "trigger": True}]
_view_trig = build_view(_trig_analysis)
check("trigger at a level in trend scores 2 pattern points",
      _view_trig["confluence"]["components"]["pattern"]["points"] == 2,
      str(_view_trig["confluence"]["components"]["pattern"]))

_far_analysis = _fake_analysis()
_far_analysis["timeframes"]["M15"]["trigger_patterns"] = [
    {"name": "HAMMER", "bias": "BULLISH", "trigger": True}]
_far_analysis["key_levels"] = {"support": {"distance": -500.0}}
_view_far = build_view(_far_analysis)
check("trigger far from any level scores only 1",
      _view_far["confluence"]["components"]["pattern"]["points"] == 1,
      str(_view_far["confluence"]["components"]["pattern"]))


section("10. MIG ANALYSE + WHY (Item G)")

_snapshot2 = dict(_snapshot)
_snapshot2["views"] = {
    "BTCUSD": build_view(_fake_analysis()),
    "XAUUSD": build_view(_fake_analysis(canonical="XAUUSD")),
}
_snapshot2["levels"] = {
    "BTCUSD": [{"type": "SUPPORT", "price": 46850.0, "score": 2.5}],
    "XAUUSD": [{"type": "RESISTANCE", "price": 3800.0, "score": 3.1}],
}
_snapshot2["patterns"] = {
    "BTCUSD": {"triggers": ["HAMMER"], "current": "HAMMER"},
    "XAUUSD": {"triggers": [], "current": None},
}

_reply = mig_chat.respond("analyse btc", _snapshot2)
check("analyse btc reports bias, grade and tradeable flag",
      "bullish" in _reply["say"] and "grade A" in _reply["say"]
      and "tradeable now" in _reply["say"], _reply["say"])
check("analyse btc names nearest level and pattern",
      "46850.00" in _reply["say"] and "HAMMER" in _reply["say"],
      _reply["say"])

_reply = mig_chat.respond("analyse gold", _snapshot2)
check("analyse gold uses the XAUUSD view",
      "XAUUSD" in _reply["say"] and "3800.00" in _reply["say"],
      _reply["say"])

_reply = mig_chat.respond("why that score for btc", _snapshot2)
check("why explains the score by component",
      "trend 2/2" in _reply["say"] and "level 2/2" in _reply["say"]
      and "costs" in _reply["say"], _reply["say"])

_reply = mig_chat.respond("analyse eth", _snapshot2)
check("analyse of an unrouted symbol does not invent a view",
      "don't know" in _reply["say"], _reply["say"])


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
