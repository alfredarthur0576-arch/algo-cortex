"""
Symbol profiles (config/symbols.yaml) - strict validation + DST.

Run: python tests/test_symbol_profiles.py
"""

import os
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import symbol_profiles as sp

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


def _write(tmp, text):
    path = Path(tmp) / "symbols.yaml"
    path.write_text(text, encoding="utf-8")
    return path


BASE = """
symbols:
  XAUUSD:
    sessions:
      - name: london
        timezone: Europe/London
        start: "08:00"
        end: "16:30"
        days: [mon, tue, wed, thu, fri]
    max_spread_atr_share: 0.05
    atr_stop_multiple: 1.5
    atr_target_multiple: 3.0
    risk_per_trade_percent: 0.5
"""


def _expect_error(name, text, needle):
    with tempfile.TemporaryDirectory() as tmp:
        try:
            sp.load(_write(tmp, text))
        except sp.ProfileError as error:
            check(name, needle in str(error), str(error))
            return
        check(name, False, "no ProfileError raised")


section("1. THE SHIPPED FILE LOADS AND MERGES")

profiles = sp.load()

check("both routed instruments load",
      set(profiles) == {"XAUUSD", "BTCUSD"}, str(sorted(profiles)))
check("XAUUSD ATR multiples are the strategy's 1.5 / 3.0",
      profiles["XAUUSD"]["atr_stop_multiple"] == 1.5
      and profiles["XAUUSD"]["atr_target_multiple"] == 3.0)
check("BTCUSD weekend rule is spread_gate_only",
      profiles["BTCUSD"]["weekend_rule"] == "spread_gate_only")
check("summary lines name both instruments",
      len(sp.merged_summary(profiles)) == 2)

section("2. VALIDATION FAILS LOUDLY ON TYPOS")

_expect_error("unknown symbol key rejected",
              BASE.replace("    sessions:", "    typo_key: 1\n    sessions:"),
              "symbols.XAUUSD: unknown key(s) ['typo_key']")
_expect_error("missing required key rejected",
              BASE.replace("    risk_per_trade_percent: 0.5\n", ""),
              "symbols.XAUUSD.risk_per_trade_percent")
_expect_error("bad timezone rejected",
              BASE.replace("Europe/London", "Nowhere/Special"),
              "unknown IANA timezone")
_expect_error("malformed time rejected",
              BASE.replace('"08:00"', '"8am"'),
              "HH:MM")
_expect_error("negative stop multiple rejected",
              BASE.replace("atr_stop_multiple: 1.5",
                           "atr_stop_multiple: -1.5"),
              "atr_stop_multiple")
_expect_error("unknown day rejected",
              BASE.replace("[mon, tue, wed, thu, fri]",
                           "[mon, funday]"),
              "unknown day")
_expect_error("unknown top-level key rejected",
              BASE + "bogus_top_level: true\n",
              "unknown key(s) ['bogus_top_level']")

section("3. SESSIONS FOLLOW NAMED TIMEZONES ACROSS DST")

def _utc_hhmm(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%H:%M")


# America/New_York springs forward Sunday 2027-03-14; Europe/London
# on Sunday 2027-03-28. A named-timezone window keeps its wall-clock
# hours and moves by one UTC hour; a fixed-UTC window would not.
fri_before_ny = date(2027, 3, 12)
mon_after_ny = date(2027, 3, 15)
fri_before_london = date(2027, 3, 26)
mon_after_london = date(2027, 3, 29)

ny_before = [w for w in sp.session_windows_utc(profiles["XAUUSD"], fri_before_ny)
             if w[2] == "new_york"]
ny_after = [w for w in sp.session_windows_utc(profiles["XAUUSD"], mon_after_ny)
            if w[2] == "new_york"]
check("NY 08:30 is 13:30 UTC while EST (before Mar 14 2027)",
      ny_before and _utc_hhmm(ny_before[0][0]) == "13:30",
      str(ny_before))
check("NY 08:30 is 12:30 UTC once EDT starts (after Mar 14 2027)",
      ny_after and _utc_hhmm(ny_after[0][0]) == "12:30",
      str(ny_after))

lon_before = [w for w in sp.session_windows_utc(
    profiles["XAUUSD"], fri_before_london) if w[2] == "london"]
lon_after = [w for w in sp.session_windows_utc(
    profiles["XAUUSD"], mon_after_london) if w[2] == "london"]
check("London 08:00 is 08:00 UTC while GMT (before Mar 28 2027)",
      lon_before and _utc_hhmm(lon_before[0][0]) == "08:00",
      str(lon_before))
check("London 08:00 is 07:00 UTC once BST starts (after Mar 28 2027)",
      lon_after and _utc_hhmm(lon_after[0][0]) == "07:00",
      str(lon_after))

weekend = sp.session_windows_utc(profiles["XAUUSD"], date(2027, 3, 13))
check("gold has no Saturday session window",
      weekend == [], str(weekend))
btc_weekend = sp.session_windows_utc(profiles["BTCUSD"], date(2027, 3, 13))
check("BTC sessions include Saturday",
      len(btc_weekend) >= 1, str(btc_weekend))

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
