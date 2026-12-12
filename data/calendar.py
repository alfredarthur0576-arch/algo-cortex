"""
Economic calendar
=================

Why this exists
---------------

Gold is a macro instrument. It moves on scheduled releases - the Fed,
CPI, payrolls - and the bot was blind to every one of them. It had
session windows and a rollover pause, and nothing else. A technical
setup forming twenty minutes before a CPI print is not a setup, it is
a coin toss with a stop attached.

What it does NOT do
-------------------

It does not predict. It refuses to open a position into a release that
has not happened yet, and it says which release and how long until it.

No API key, no download
-----------------------

Built on urllib and json, both standard library. Several calendar
APIs need a key or a paid tier; this one derives the schedule from the
recurrence rules that are published and stable - payrolls is the
first Friday of the month, the FOMC meets on a known calendar, CPI
lands mid-month - so the bot carries its own calendar rather than
depending on a service that can be down, rate-limited or changed.

That is a deliberate trade. A hardcoded schedule drifts from reality
when a release is moved; see `KNOWN_EXCEPTIONS` and `verify_against`
for what that costs and how to check it.

Timezone
--------

Everything is UTC. Releases are stamped 12:30 or 13:30 UTC, which is
the local time in New York, and gold's reaction is to the local one.
"""

import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone

# How far ahead to refuse. A setup is refused inside this window.
DEFAULT_BLACKOUT_MINUTES = 30

# How long after a release the market is still reacting. Entering
# straight into the aftermath is entering into a spread that has not
# finished repricing.
DEFAULT_COOLDOWN_MINUTES = 15

CACHE_TTL_SECONDS = 900
CACHE_PATH = None          # set by init(); keeps the bot off the network

# Releases that are moved by hand, which recurrence rules cannot know.
# Keyed by (year, month). Empty means "nothing known to be moved".
KNOWN_EXCEPTIONS = {}

HIGH_IMPACT = "HIGH"
MEDIUM = "MEDIUM"

# The derived schedule carries FOMC dates as a literal list. Nothing
# fetches them, so nothing notices when the list runs out - and a
# calendar that has quietly stopped knowing about Fed decisions is
# indistinguishable from one that knows there are none. This is the
# horizon at which the list is reported as expiring.
FOMC_WARN_DAYS = 60


def _nth_weekday(year, month, weekday, n):
    """The n-th `weekday` (Mon=0) of a month. n=-1 means the last."""
    if n > 0:
        d = datetime(year, month, 1, tzinfo=timezone.utc)
        delta = (weekday - d.weekday()) % 7 + (n - 1) * 7
        return d + timedelta(days=delta)

    # Last: walk forward to the final one in the month.
    d = datetime(year, month, 28, tzinfo=timezone.utc)
    while True:
        nxt = d + timedelta(days=7)
        if nxt.month != month:
            return d
        d = nxt


def _first_weekday_after(year, month, weekday, minimum_day):
    d = datetime(year, month, minimum_day, tzinfo=timezone.utc)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    return d


def _schedule(year, month):
    """
    High-impact USD releases for one month.

    Derived from published recurrence, not fetched. Times are UTC:
    12:30 for US data (08:30 New York), 19:00 for the FOMC decision
    (15:00 New York).
    """
    events = []

    # Non-farm payrolls: first Friday, 12:30 UTC - unless BLS has
    # announced the actual release date (NFP_RELEASES below), which
    # wins. The recurrence is wrong whenever a holiday or shutdown
    # moves the release (e.g. January 2027 lands on the 8th, not the
    # 1st Friday), and an official date beats a rule every time.
    nfp = _dated_release(NFP_RELEASES, year, month) or _nth_weekday(
        year, month, 4, 1)
    events.append({
        "at": nfp.replace(hour=12, minute=30),
        "name": "Non-Farm Payrolls",
        "currency": "USD",
        "impact": HIGH_IMPACT,
        "rule": "first Friday of the month",
    })

    # CPI: usually around the 10th-14th, 12:30 UTC - unless BLS has
    # announced the actual release date (CPI_RELEASES below), which
    # wins over the recurrence.
    cpi = _dated_release(CPI_RELEASES, year, month) or \
        _first_weekday_after(year, month, 2, 10)
    events.append({
        "at": cpi.replace(hour=12, minute=30),
        "name": "CPI",
        "currency": "USD",
        "impact": HIGH_IMPACT,
        "rule": "first Tuesday on or after the 10th",
    })

    # FOMC rate decision: eight scheduled meetings a year. The dates
    # are announced a year ahead and do move, so this is the weakest
    # part of the schedule and is called out rather than hidden.
    for fomc in _fomc_dates():
        if fomc.year == year and fomc.month == month:
            events.append({
                "at": fomc.replace(hour=19, minute=0),
                "name": "FOMC Rate Decision",
                "currency": "USD",
                "impact": HIGH_IMPACT,
                "rule": "announced schedule",
            })

    # PCE, mid-month, 12:30 UTC.
    pce = _first_weekday_after(year, month, 4, 13)
    events.append({
        "at": pce.replace(hour=12, minute=30),
        "name": "Core PCE",
        "currency": "USD",
        "impact": MEDIUM,
        "rule": "first Friday on or after the 13th",
    })

    return sorted(events, key=lambda e: e["at"])


# Announced FOMC decision dates. Replace each year; they move.
FOMC_2026 = [
    datetime(2026, 1, 28, tzinfo=timezone.utc),
    datetime(2026, 3, 18, tzinfo=timezone.utc),
    datetime(2026, 4, 29, tzinfo=timezone.utc),
    datetime(2026, 6, 17, tzinfo=timezone.utc),
    datetime(2026, 7, 29, tzinfo=timezone.utc),
    datetime(2026, 9, 16, tzinfo=timezone.utc),
    datetime(2026, 10, 28, tzinfo=timezone.utc),
    datetime(2026, 12, 9, tzinfo=timezone.utc),
]

# 2027 FOMC decision days (second day of each meeting), fetched from
# the Federal Reserve's meeting calendar 2026-12-12:
# https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm
# (2027 section). Replace annually; _fomc_dates() discovers any
# FOMC_* literal automatically, and fomc_coverage() warns before the
# list runs out.
FOMC_2027 = [
    datetime(2027, 1, 27, tzinfo=timezone.utc),
    datetime(2027, 3, 17, tzinfo=timezone.utc),
    datetime(2027, 4, 28, tzinfo=timezone.utc),
    datetime(2027, 6, 9, tzinfo=timezone.utc),
    datetime(2027, 7, 28, tzinfo=timezone.utc),
    datetime(2027, 9, 15, tzinfo=timezone.utc),
    datetime(2027, 10, 27, tzinfo=timezone.utc),
    datetime(2027, 11, 17, tzinfo=timezone.utc),
]

# Official BLS release dates (all 08:30 ET; this module keeps its
# established 12:30 UTC convention for US data). Fetched from the
# BLS release schedules 2026-12-12:
#   CPI:  https://www.bls.gov/schedule/news_release/cpi.htm
#   NFP:  https://www.bls.gov/schedule/news_release/empsit.htm
# Keyed by RELEASE month. These override the recurrence rules in
# _schedule() wherever both exist. The late-2026 tail is included so
# the current winter is exact, not derived.
CPI_RELEASES = [
    datetime(2026, 11, 10, tzinfo=timezone.utc),
    datetime(2026, 12, 10, tzinfo=timezone.utc),
    datetime(2027, 1, 13, tzinfo=timezone.utc),
    datetime(2027, 2, 11, tzinfo=timezone.utc),
    datetime(2027, 3, 10, tzinfo=timezone.utc),
    datetime(2027, 4, 13, tzinfo=timezone.utc),
    datetime(2027, 5, 12, tzinfo=timezone.utc),
    datetime(2027, 6, 10, tzinfo=timezone.utc),
    datetime(2027, 7, 14, tzinfo=timezone.utc),
    datetime(2027, 8, 11, tzinfo=timezone.utc),
    datetime(2027, 9, 14, tzinfo=timezone.utc),
    datetime(2027, 10, 14, tzinfo=timezone.utc),
    datetime(2027, 11, 10, tzinfo=timezone.utc),
    datetime(2027, 12, 10, tzinfo=timezone.utc),
]

NFP_RELEASES = [
    datetime(2026, 11, 6, tzinfo=timezone.utc),
    datetime(2026, 12, 4, tzinfo=timezone.utc),
    datetime(2027, 1, 8, tzinfo=timezone.utc),
    datetime(2027, 2, 5, tzinfo=timezone.utc),
    datetime(2027, 3, 5, tzinfo=timezone.utc),
    datetime(2027, 4, 2, tzinfo=timezone.utc),
    datetime(2027, 5, 7, tzinfo=timezone.utc),
    datetime(2027, 6, 4, tzinfo=timezone.utc),
    datetime(2027, 7, 2, tzinfo=timezone.utc),
    datetime(2027, 8, 6, tzinfo=timezone.utc),
    datetime(2027, 9, 3, tzinfo=timezone.utc),
    datetime(2027, 10, 8, tzinfo=timezone.utc),
    datetime(2027, 11, 5, tzinfo=timezone.utc),
    datetime(2027, 12, 3, tzinfo=timezone.utc),
]


def _dated_release(dates, year, month):
    """The announced release date in (year, month), or None."""
    for d in dates:
        if d.year == year and d.month == month:
            return d

    return None


# Optional operator overrides: config/events.yaml. An entry there
# replaces (same name + instant) or removes (remove: true) a derived
# event, or adds a new one. Missing file = no overrides. This is
# the escape hatch for a release the derived schedule gets wrong
# without editing code.
import os as _os

EVENTS_PATH = _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
    "config", "events.yaml",
)

_yaml_cache = {"mtime": None, "events": [], "errors": []}


def _yaml_overrides():
    """Parsed config/events.yaml overrides, cached by file mtime."""
    try:
        mtime = _os.path.getmtime(EVENTS_PATH)
    except OSError:
        return [], []

    if _yaml_cache["mtime"] == mtime:
        return _yaml_cache["events"], _yaml_cache["errors"]

    events, errors = [], []

    try:
        import yaml

        with open(EVENTS_PATH, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle) or {}

        for entry in raw.get("events") or []:
            try:
                name = str(entry["name"])
                at_raw = str(entry["at"])
                at = datetime.fromisoformat(
                    at_raw.replace("Z", "+00:00"))
                if at.tzinfo is None:
                    at = at.replace(tzinfo=timezone.utc)

                events.append({
                    "name": name,
                    "at": at.astimezone(timezone.utc),
                    "currency": str(entry.get("currency", "USD")),
                    "impact": str(entry.get("impact", HIGH_IMPACT)),
                    "remove": bool(entry.get("remove", False)),
                })

            except Exception as error:
                errors.append(f"events.yaml entry skipped: {error}")

    except Exception as error:
        errors.append(f"events.yaml unreadable: {error}")

    _yaml_cache.update({"mtime": mtime, "events": events, "errors": errors})
    return events, errors


def _fomc_dates():
    """
    Every announced FOMC decision date this module knows, sorted.

    Read from the module's own FOMC_* literals rather than from one
    hardcoded name, so adding FOMC_2027 is enough - there is no second
    place to remember.
    """
    dates = set()

    for name, value in globals().items():
        if not name.startswith("FOMC_"):
            continue
        if not isinstance(value, (list, tuple)):
            continue
        for item in value:
            if not isinstance(item, datetime):
                continue
            if item.tzinfo is None:
                item = item.replace(tzinfo=timezone.utc)
            dates.add(item)

    return sorted(dates)


def fomc_coverage(when=None, warn_days=FOMC_WARN_DAYS):
    """
    How far the announced FOMC schedule actually reaches.

    States:

      ok        a future FOMC date exists and the list does not run out
                inside `warn_days`
      expiring  future dates remain, but the last one is within
                `warn_days` - add the next year before it passes
      expired   every known date is in the past; the schedule is blind
      unknown   no parseable FOMC dates at all

    This is a COVERAGE report, not a gate. It never changes `check()`'s
    pass/fail. An unknown or expired schedule is a reason to look at the
    calendar, not a reason to stop trading - the bot still has the
    derived NFP/CPI rules and its price-based gates.
    """
    now = when or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    if not isinstance(now, datetime):
        now = datetime.now(timezone.utc)

    dates = _fomc_dates()

    if not dates:
        return {
            "state": "unknown",
            "ok": False,
            "warn_days": int(warn_days),
            "next": None,
            "last_known": None,
            "days_to_expiry": None,
            "warning": (
                "FOMC coverage is UNKNOWN: no announced FOMC dates are "
                "loaded, so the calendar cannot see Fed decisions. This "
                "does not block trading, but the schedule needs adding."
            ),
            "blocks_trading": False,
            "source": "derived schedule (no API key, no download)",
        }

    last = dates[-1]
    last_decision = last.replace(hour=19, minute=0)
    days_to_expiry = (last_decision - now).total_seconds() / 86400.0

    future = [d for d in dates if d.replace(hour=19, minute=0) > now]
    next_fomc = future[0].replace(hour=19, minute=0) if future else None

    if days_to_expiry < 0:
        state = "expired"
        warning = (
            "FOMC coverage is EXPIRED: the last announced date was %s. "
            "No further Fed decision dates are known, so the calendar is "
            "blind to FOMC. This does not block trading; add the next "
            "year's announced dates."
            % last_decision.strftime("%Y-%m-%d")
        )
    elif days_to_expiry <= warn_days:
        state = "expiring"
        warning = (
            "FOMC coverage EXPIRES on %s (%d days). Add the next year's "
            "announced dates before then. This warning does not block "
            "trading."
            % (last_decision.strftime("%Y-%m-%d"), int(days_to_expiry))
        )
    else:
        state = "ok"
        warning = None

    return {
        "state": state,
        "ok": state == "ok",
        "warn_days": int(warn_days),
        "next": next_fomc.isoformat() if next_fomc else None,
        "last_known": last_decision.isoformat(),
        "days_to_expiry": round(days_to_expiry, 1),
        "warning": warning,
        "blocks_trading": False,
        "source": "derived schedule (no API key, no download)",
    }


def upcoming(when=None, days_ahead=7, minutes_back=0):
    """
    Every event in the window, nearest first.

    `minutes_back` reaches into the past. Without it a release that
    has just happened is filtered out by `now <= event["at"]` and the
    post-release cooldown can never fire - which is precisely when it
    matters most, because that is when the spread is still moving.
    """
    now = when or datetime.now(timezone.utc)
    horizon = now + timedelta(days=days_ahead)
    floor = now - timedelta(minutes=minutes_back)

    seen, out = set(), []

    # Two months back and three forward covers any window without
    # special cases at a month boundary.
    year, month = now.year, now.month
    for offset in range(-2, 3):
        y = year + (month - 1 + offset) // 12
        m = (month - 1 + offset) % 12 + 1
        for event in _schedule(y, m):
            key = (event["name"], event["at"])
            if key in seen:
                continue
            seen.add(key)
            if floor <= event["at"] <= horizon:
                out.append(event)

    # Operator overrides from config/events.yaml: replace by
    # (name, instant), remove when flagged, otherwise add. Overrides
    # outside the window are ignored here - upcoming() is a windowed
    # view, and the derived schedule already covers it.
    overrides, _errors = _yaml_overrides()

    for override in overrides:
        key = (override["name"], override["at"])
        out = [e for e in out if (e["name"], e["at"]) != key]

        if override["remove"]:
            continue

        if floor <= override["at"] <= horizon:
            out.append({
                "at": override["at"],
                "name": override["name"],
                "currency": override["currency"],
                "impact": override["impact"],
                "rule": "config/events.yaml",
            })

    return sorted(out, key=lambda e: e["at"])


def check(when=None, blackout_minutes=DEFAULT_BLACKOUT_MINUTES,
          cooldown_minutes=DEFAULT_COOLDOWN_MINUTES,
          minimum_impact=HIGH_IMPACT):
    """
    Is it safe to open right now?

    Returns the same shape every other gate returns: a `pass` flag, a
    human `reason`, and the facts behind the verdict so a refusal can
    be audited rather than merely obeyed.

    `reason` is set on BOTH outcomes. A gate that says nothing when it
    passes is indistinguishable from a gate that is not running.
    """
    now = when or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    coverage = fomc_coverage(now)

    result = {
        "pass": True,
        "reason": None,
        "checked": True,
        "event": None,
        "minutes_to": None,
        "minutes_since": None,
        "next": None,
        "blackout_minutes": blackout_minutes,
        "cooldown_minutes": cooldown_minutes,
        "source": "derived schedule (no API key, no download)",
        # Coverage, not a verdict. On 2026-10-26 this list runs out in
        # 44 days and nothing said so. The warning is carried beside the
        # gate result so the dashboard, the session check and MiG can
        # all show the same sentence without changing pass/fail.
        "fomc": coverage,
        "warning": coverage.get("warning"),
    }

    events = upcoming(now, days_ahead=2, minutes_back=cooldown_minutes + 5)

    ranked = [
        e for e in events
        if e["impact"] == HIGH_IMPACT or minimum_impact == "ALL"
    ]

    for event in ranked:
        delta = (event["at"] - now).total_seconds() / 60.0

        # Before the release, inside the blackout.
        if 0 <= delta <= blackout_minutes:
            result["pass"] = False
            result["event"] = event
            result["minutes_to"] = round(delta, 1)
            result["reason"] = (
                f"{event['name']} lands in {delta:.0f} minutes. Opening "
                f"into a release the market has already priced is a "
                f"coin toss with a stop attached."
            )
            return result

        # After the release, still repricing.
        if -cooldown_minutes <= delta < 0:
            result["pass"] = False
            result["event"] = event
            result["minutes_since"] = round(-delta, 1)
            result["reason"] = (
                f"{event['name']} released {abs(delta):.0f} minutes ago "
                f"and gold is still repricing. The spread has not "
                f"settled."
            )
            return result

    # "Next" means next. An event that has already happened is not
    # next, and reporting "in -0.3 hours" reads as a clock fault.
    following = next(
        (e for e in ranked if e["at"] > now), None
    )

    if following:
        minutes = (following["at"] - now).total_seconds() / 60.0
        result["next"] = {
            "name": following["name"],
            "at": following["at"].isoformat(),
            "minutes_away": round(minutes, 1),
        }
        result["reason"] = (
            f"No release within the blackout. Next: "
            f"{following['name']} in {minutes / 60:.1f} hours."
        )
    else:
        result["reason"] = "No high-impact USD release in the next 48h."

    return result


def verify_against(live_events, when=None):
    """
    Compare this schedule with a fetched one.

    The recurrence rules drift - a release gets moved for a holiday and
    no rule knows. This is the check that catches it, and it is not
    run automatically because it needs a data source.
    """
    derived = {
        e["name"]: e["at"].replace(microsecond=0)
        for e in upcoming(when or datetime.now(timezone.utc), days_ahead=45)
    }

    mismatches = []

    for event in live_events:
        name = event.get("name")
        when_utc = event.get("at")
        if name in derived and when_utc:
            if abs((when_utc - derived[name]).total_seconds()) > 3600:
                mismatches.append({
                    "name": name,
                    "derived": derived[name].isoformat(),
                    "live": when_utc.isoformat(),
                })

    return mismatches