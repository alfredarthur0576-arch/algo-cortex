"""
FOMC COVERAGE - the list runs out, and nothing used to say so.

THE DEFECT
----------

`data/calendar.py` carries `FOMC_2026` as a literal list ending on
2026-12-09. On 2026-10-26 that is 44 days away. When the list runs out,
the calendar does not become wrong - it becomes SILENT: every month after
December has no FOMC decision, and no code path distinguishes "no meeting
scheduled" from "nobody updated the list".

This test pins a COVERAGE report, not a gate:

  * ok        a future date exists and the list does not expire inside
              60 days
  * expiring  future dates remain, but the last is within 60 days
  * expired   every known date is past
  * unknown   no parseable dates at all

`blocks_trading` is false in every state, and `check()`'s existing
pass/fail is unchanged. The warning is carried so status and MiG can show
it, not so the bot can stop.

Run with:  python tests/test_fomc_expiry.py
"""
import os
import sys
from datetime import datetime, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_isolation.isolate()
sys.path.insert(0, _ROOT)

import mig.chat as mig_chat
from data import calendar

_tests = []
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


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


# ============================================================
# 1. THE FOUR STATES
# ============================================================

@test
def test_the_2026_list_is_reported_as_expiring_today():
    coverage = calendar.fomc_coverage(utc(2026, 10, 26, 5, 0))

    check("expiring: state is expiring",
          coverage["state"] == "expiring", coverage["state"])
    check("expiring: it is not ok", coverage["ok"] is False)
    check("expiring: the next FOMC is the next announced date",
          coverage["next"] is not None and "2026-10-28" in coverage["next"],
          str(coverage["next"]))
    check("expiring: the last known date is 2026-12-09",
          "2026-12-09" in (coverage["last_known"] or ""),
          coverage["last_known"])
    check("expiring: the warning is visible",
          bool(coverage["warning"]) and "EXPIRES" in coverage["warning"],
          coverage["warning"])
    check("expiring: it never blocks trading",
          coverage["blocks_trading"] is False)


@test
def test_an_expired_list_says_so():
    coverage = calendar.fomc_coverage(utc(2027, 1, 2, 12, 0))

    check("expired: state is expired",
          coverage["state"] == "expired", coverage["state"])
    check("expired: there is no next date", coverage["next"] is None,
          str(coverage["next"]))
    check("expired: the warning says EXPIRED",
          "EXPIRED" in (coverage["warning"] or ""), coverage["warning"])
    check("expired: it never blocks trading",
          coverage["blocks_trading"] is False)


@test
def test_an_empty_list_is_unknown_not_a_quiet_year():
    saved = calendar.FOMC_2026
    calendar.FOMC_2026 = []

    try:
        coverage = calendar.fomc_coverage(utc(2026, 10, 26, 5, 0))
    finally:
        calendar.FOMC_2026 = saved

    check("unknown: state is unknown",
          coverage["state"] == "unknown", coverage["state"])
    check("unknown: there is no next date", coverage["next"] is None)
    check("unknown: the warning says UNKNOWN",
          "UNKNOWN" in (coverage["warning"] or ""), coverage["warning"])
    check("unknown: it never blocks trading",
          coverage["blocks_trading"] is False)


@test
def test_a_fresh_list_is_ok_and_silent():
    coverage = calendar.fomc_coverage(utc(2026, 1, 2, 12, 0))

    check("ok: state is ok", coverage["state"] == "ok", coverage["state"])
    check("ok: there is no warning", coverage["warning"] is None,
          coverage["warning"])
    check("ok: blocks_trading is false",
          coverage["blocks_trading"] is False)


# ============================================================
# 2. BLOCKING BEHAVIOUR IS UNCHANGED
# ============================================================

@test
def test_check_still_refuses_inside_the_cpi_blackout():
    # Derive the date rather than hardcoding it: the point is that the
    # gate still refuses, not that this file knows the recurrence rule.
    cpi = next(
        event for event in calendar.upcoming(
            utc(2026, 11, 1), days_ahead=30)
        if event["name"] == "CPI"
    )
    when = cpi["at"].replace(minute=0)       # 30 minutes before the release
    verdict = calendar.check(when=when)

    check("check: CPI still refuses inside 30 minutes",
          verdict["pass"] is False, verdict["reason"])
    check("check: the refusing event is CPI",
          (verdict.get("event") or {}).get("name") == "CPI",
          str(verdict.get("event")))
    check("check: the coverage warning is carried beside it",
          verdict.get("fomc", {}).get("state") == "expiring",
          str(verdict.get("fomc")))
    check("check: the warning does not become the reason",
          "FOMC coverage" not in (verdict["reason"] or ""),
          verdict["reason"])


@test
def test_check_still_passes_outside_the_window():
    cpi = next(
        event for event in calendar.upcoming(
            utc(2026, 11, 1), days_ahead=30)
        if event["name"] == "CPI"
    )
    when = cpi["at"].replace(hour=6)          # hours before the release
    verdict = calendar.check(when=when)

    check("check: quiet time still passes", verdict["pass"] is True,
          verdict["reason"])
    check("check: and still carries the warning",
          verdict.get("warning") is not None, str(verdict.get("warning")))


# ============================================================
# 3. MiG SEES IT
# ============================================================

@test
def test_mig_status_surfaces_the_warning():
    status = {
        "engine_up": True,
        "entries_enabled": True,
        "last_scan": datetime.now(timezone.utc).timestamp(),
        "prices": {"XAUUSD": 4012.9},
        "open_positions": [],
        "decisions": {
            "XAUUSD": {
                "decision": "WAITING", "blocking_rule": None,
                "gate_class": None, "reason": "waiting",
                "quality_score": 6, "quality_maximum": 9,
                "regime": "RANGING",
            }
        },
        "calendar": calendar.fomc_coverage(utc(2026, 10, 26, 5, 0)),
    }

    answer = mig_chat.respond("status", status)

    check("mig: the intent is status", answer["intent"] == "status")
    check("mig: the FOMC warning is in the reply",
          "FOMC coverage EXPIRES" in answer["say"], answer["say"])
    check("mig: the reply still reports the verdict",
          "Regime RANGING" in answer["say"], answer["say"])


def main():
    print("=" * 74)
    print("FOMC COVERAGE - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        print()
        print(name.replace("_", " ").upper())
        try:
            fn()
        except Exception as exc:                                   # noqa: BLE001
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))

    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
