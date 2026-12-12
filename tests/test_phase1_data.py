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

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
