"""
DATA PROVENANCE GATE REGRESSION TESTS
=====================================

Where the numbers behind a decision came from.

The defect
----------

The resolver's preference order is MT5, then Binance for crypto, then
Yahoo for everything else, and it falls through that list silently. No
other gate in this project asked where the numbers came from: the
score check asked whether the signal was good, the session filter
whether the market was open, the risk gates whether the account could
fund it. None of them asked whether the price belonged to the
instrument being traded.

Measured on this project, with the terminal genuinely detached:

    XAUUSD -> yahoo | "yahoo serves XAUUSD"

That reason string is the only record of the substitution. Everything
downstream then describes GC=F - a COMEX futures contract, its own
session, its own basis - while the risk engine sizes a spot metal
position against the broker's own symbol specification. The numbers
are individually defensible and jointly wrong.

Three refusals
--------------

    1. the wrong provider     gold served by anything but MT5
    2. a stale quote          a price from a market that moved on
    3. invalid candles        too few, malformed, out of order, old

And the fourth case, which is the one that makes the gate usable: a
closed market also produces no ticks, and a gate that cannot tell a
closed market from a dead feed either blocks every weekend or
tolerates every outage.

These tests run with no terminal attached. That is deliberate - a
provenance gate that can only be proven with a broker connected is a
gate nobody can verify before they need it.

Run: python tests/test_provider_source.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import datetime
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


print("=" * 76)
print("DATA PROVENANCE GATE REGRESSION TESTS")
print("=" * 76)

import config
from data import provenance
from providers import resolver


# ============================================================
section("1. GOLD IS PINNED TO MT5")
# ============================================================

check("XAUUSD is pinned to MT5",
      provenance.required_providers("XAUUSD") == ["mt5"],
      str(provenance.required_providers("XAUUSD")))

check("nothing else is pinned",
      list(config.REQUIRED_PROVIDERS) == ["XAUUSD"],
      str(list(config.REQUIRED_PROVIDERS)))

# An unpinned instrument keeps the resolver's preference order. The
# gate is not a global lockdown.
check("an unpinned instrument has no requirement",
      provenance.required_providers("EURUSD") == [],
      str(provenance.required_providers("EURUSD")))


# ============================================================
section("2. THE WRONG PROVIDER IS REFUSED")
# ============================================================

for served, should_pass in (
    ("mt5", True),
    ("yahoo", False),
    ("binance", False),
    (None, False),
    ("", False),
):
    verdict = provenance.check_provider("XAUUSD", served)

    check(f"gold served by {served!r} "
          f"{'passes' if should_pass else 'is refused'}",
          verdict["ok"] is should_pass, str(verdict))

verdict = provenance.check_provider("XAUUSD", "yahoo")

check("the refusal names both providers",
      "yahoo" in verdict["reason"] and "mt5" in verdict["reason"],
      verdict["reason"])

check("  ...and says why they are not interchangeable",
      "not interchangeable" in verdict["reason"], verdict["reason"])

check("  ...rather than merely reporting the substitution",
      "Refused" in verdict["reason"], verdict["reason"])

verdict = provenance.check_provider("XAUUSD", None)

check("an unidentifiable source is refused, not assumed",
      verdict["ok"] is False and "assumed" in verdict["reason"],
      verdict["reason"])

# An unpinned instrument is not affected.
check("an unpinned instrument passes on any provider",
      provenance.check_provider("EURUSD", "yahoo")["ok"] is True)

check("  ...including one that cannot be identified",
      provenance.check_provider("EURUSD", None)["ok"] is True,
      "an unpinned instrument has nothing to be substituted from")


# ============================================================
section("3. A STALE QUOTE IS REFUSED")
# ============================================================

NOW = datetime.datetime(2026, 10, 14, 12, 0, tzinfo=datetime.timezone.utc)
LIMIT = config.QUOTE_MAX_AGE_SECONDS


def quote_at(age_seconds, **extra):
    stamp = NOW.timestamp() - age_seconds

    row = {
        "platform": "MetaTrader 5",
        "bid": 4195.093,
        "ask": 4195.143,
        "mid": 4195.118,
        "time": int(stamp),
        "time_msc": int(stamp * 1000),
    }

    row.update(extra)

    return row


check("the market counts as open on a Wednesday lunchtime",
      provenance.market_open(NOW) is True)

check("gold during the session",
      provenance.check_quote("XAUUSD", quote_at(5), now=NOW)["ok"] is True)

check("gold right at the limit",
      provenance.check_quote("XAUUSD", quote_at(LIMIT), now=NOW)["ok"] is True)

for age, label in (
    (LIMIT + 1, "one second past the limit"),
    (300, "five minutes old"),
    (3600, "an hour old"),
):
    verdict = provenance.check_quote("XAUUSD", quote_at(age), now=NOW)

    check(f"a quote {label} is refused", verdict["ok"] is False, str(verdict))

    check("  ...and the reason quotes the age and the limit",
          "seconds old" in verdict["reason"]
          and str(LIMIT) in verdict["reason"],
          verdict["reason"])

check("the age is measured from the quote's own timestamp",
      provenance.quote_age_seconds(quote_at(60), NOW) == 60.0,
      str(provenance.quote_age_seconds(quote_at(60), NOW)))

# ---- no quote, no timestamp ---------------------------------

verdict = provenance.check_quote("XAUUSD", None, now=NOW)

check("no quote at all is refused", verdict["ok"] is False, str(verdict))

for label, quote in (
    ("no timestamps", {"bid": 4195.0, "ask": 4195.1}),
    ("a zero timestamp", {"bid": 4195.0, "time": 0, "time_msc": 0}),
    ("an unparseable timestamp",
     {"bid": 4195.0, "time": "recently", "time_msc": None}),
):
    verdict = provenance.check_quote("XAUUSD", quote, now=NOW)

    check(f"a quote with {label} is refused",
          verdict["ok"] is False, str(verdict))

    check("  ...and an unknown age is not called a fresh one",
          "unknown age is not a fresh one" in verdict["reason"],
          verdict["reason"])

# ---- a clock that disagrees ---------------------------------

future = quote_at(-600)

verdict = provenance.check_quote("XAUUSD", future, now=NOW)

check("a quote timestamped in the future is refused",
      verdict["ok"] is False, str(verdict))

check("  ...because a wrong clock passes a freshness gate forever",
      "clocks" in verdict["reason"] or "clock" in verdict["reason"],
      verdict["reason"])

# ---- a closed market is not a stale quote -------------------
#
# A Sunday AFTER the reference instant. A Sunday before it would put
# a day-old quote in the future, where the clock-disagreement check
# correctly refuses it - which is why the ordering here matters and
# is not incidental.

SUNDAY = datetime.datetime(2026, 10, 18, 14, 0,
                           tzinfo=datetime.timezone.utc)

check("the market counts as closed on a Sunday",
      provenance.market_open(SUNDAY) is False)

def quote_from(reference, age_seconds=0, **extra):
    stamp = reference.timestamp() - age_seconds

    row = {
        "platform": "MetaTrader 5",
        "bid": 4195.093,
        "ask": 4195.143,
        "mid": 4195.118,
        "time": int(stamp),
        "time_msc": int(stamp * 1000),
    }

    row.update(extra)

    return row


verdict = provenance.check_quote(
    "XAUUSD", quote_from(SUNDAY, 86400), now=SUNDAY
)

check("a day-old quote on a Sunday is not refused",
      verdict["ok"] is True, str(verdict))

check("  ...but it is reported rather than passed over in silence",
      "market is closed" in verdict["reason"], verdict["reason"])

check("  ...so a closed market and a dead feed stay distinguishable",
      verdict["age_seconds"] == 86400.0
      and verdict["timestamp_known"] is True,
      str(verdict))

# And the difference is a real one, not a weekend exemption.
check("the same age during the session IS refused",
      provenance.check_quote(
          "XAUUSD", quote_from(NOW, 86400), now=NOW
      )["ok"] is False)


# ============================================================
section("4. INVALID CANDLES ARE REFUSED")
# ============================================================

MINIMUM = config.MIN_CANDLES_FOR_INDICATORS


def candles(count=300, timeframe="M15", reference=None, corrupt=None,
            age_seconds=0):
    """
    A healthy series ending at `reference`, with a controlled defect.

    Anchored to the fixed NOW rather than to time.time(). The first
    version of this helper built candles from the wall clock while
    every check ran against NOW, so a "healthy" series looked three
    days stale and the gate correctly refused it - a test that failed
    for a reason that had nothing to do with the gate.
    """
    span = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
            "H1": 3600, "H4": 14400, "D1": 86400}[timeframe]

    reference = reference if reference is not None else NOW.timestamp()

    # age_seconds shifts the newest candle, which is what "stale"
    # means here: the series stopped that long ago.
    base = reference - count * span - age_seconds

    rows = []

    for index in range(count):
        stamp = int(base + index * span)
        price = 4195.0 + (index % 20) * 0.1

        rows.append({
            "time": stamp,
            "open": price,
            "high": price + 0.5,
            "low": price - 0.5,
            "close": price + 0.1,
            "volume": 100,
        })

    if corrupt == "negative_price":
        rows[-1]["close"] = -5.0

    elif corrupt == "nan_price":
        rows[-1]["close"] = float("nan")

    elif corrupt == "impossible_range":
        rows[-1]["high"] = rows[-1]["low"] - 10.0

    elif corrupt == "duplicate":
        rows[-1] = dict(rows[-2])

    elif corrupt == "unordered":
        rows[5], rows[6] = rows[6], rows[5]

    elif corrupt == "stale":
        rows = [
            dict(row, time=row["time"] - 86400) for row in rows
        ]

    return rows


def candles_at(reference, **kwargs):
    """A series anchored to a reference other than NOW."""
    kwargs["reference"] = reference.timestamp()

    return candles(**kwargs)


healthy = {tf: candles(timeframe=tf) for tf in config.SCAN_TIMEFRAMES}

verdict = provenance.check_candles("XAUUSD", healthy, now=NOW)

check("a healthy series passes", verdict["ok"] is True, str(verdict)[:200])

check("  ...and every required timeframe was actually checked",
      set(verdict["per_timeframe"]) == set(config.SCAN_TIMEFRAMES),
      str(sorted(verdict["per_timeframe"])))

# ---- too few -------------------------------------------------

verdict = provenance.check_candles(
    "XAUUSD", {tf: candles(timeframe=tf)
               for tf in config.SCAN_TIMEFRAMES}
    | {"H1": candles(count=MINIMUM - 1, timeframe="H1")},
    now=NOW,
)

check("a timeframe below the indicator minimum is refused",
      verdict["ok"] is False, str(verdict)[:200])

check("  ...and says how many candles there were",
      "fewer than the" in verdict["reason"], verdict["reason"])

# ---- malformed ----------------------------------------------

for defect, label in (
    ("negative_price", "a negative price"),
    ("nan_price", "a price that is not a real number"),
    ("impossible_range", "a high below its low"),
    ("duplicate", "two candles sharing a timestamp"),
    ("unordered", "candles out of time order"),
    ("stale", "a series that stopped a day ago"),
):
    verdict = provenance.check_candles(
        "XAUUSD",
        {tf: candles(timeframe=tf, corrupt=defect)
         for tf in config.SCAN_TIMEFRAMES},
        now=NOW,
    )

    check(f"{label} is refused", verdict["ok"] is False, str(verdict)[:160])

check("no candles at all is refused",
      provenance.check_candles("XAUUSD", {}, now=NOW)["ok"] is False)

# A stale series on a closed market is reported, not refused - the
# same distinction the quote check makes, for the same reason.
verdict = provenance.check_candles(
    "XAUUSD",
    {tf: candles_at(SUNDAY, timeframe=tf, age_seconds=86400)
     for tf in config.SCAN_TIMEFRAMES},
    now=SUNDAY,
)

check("a stale series on a Sunday is not refused",
      verdict["ok"] is True, str(verdict)[:250])

check("  ...but the old candle is still reported",
      any("minutes old" in problem
          for problems in (
              entry["problems"] for entry
              in verdict["per_timeframe"].values()
          )
          for problem in problems),
      str(verdict["per_timeframe"]["M15"]))

# And the same series during the session is refused, so the weekend
# exemption is about the clock rather than about being lenient.
verdict = provenance.check_candles(
    "XAUUSD",
    {tf: candles(timeframe=tf, corrupt="stale")
     for tf in config.SCAN_TIMEFRAMES},
    now=NOW,
)

check("the same stale series during the session IS refused",
      verdict["ok"] is False, str(verdict)[:200])


# ============================================================
section("5. THE RESOLVER NO LONGER SUBSTITUTES SILENTLY")
# ============================================================

saved_path = config.MT5_TERMINAL_PATH
saved_connected = resolver._mt5_connected

try:
    # ---- MT5 unavailable --------------------------------------
    resolver._mt5_connected = lambda: False
    resolver.reset()

    assignment = resolver.resolve()

    check("gold is assigned nothing when the terminal is down",
          "XAUUSD" not in assignment, str(sorted(assignment)))

    check("  ...rather than being handed to Yahoo",
          (resolver.get_provider_for("XAUUSD") or None) is None,
          str(resolver.get_provider_for("XAUUSD")))

    reason = resolver.reason_for("XAUUSD")

    check("  ...and the reason says so, naming the pin",
          "pinned to mt5" in reason, reason)

    check("  ...and explains the refusal, not just the absence",
          "Refusing to substitute" in reason, reason)

    check("  ...so the default 'not resolved' cannot hide it",
          reason != "not resolved", reason)

    # An unpinned instrument still falls back. The fix is aimed at
    # the instruments that cannot be substituted for, not at the
    # dashboard.
    check("an unpinned instrument still falls back normally",
          resolver.get_provider_for("EURUSD") is not None,
          str(resolver.get_provider_for("EURUSD")))

    check("  ...and says plainly that it fell back",
          "yahoo serves EURUSD" in resolver.reason_for("EURUSD")
          or "binance serves EURUSD" in resolver.reason_for("EURUSD"),
          resolver.reason_for("EURUSD"))

    # ---- reads return nothing, not another instrument ---------
    check("a quote for pinned gold is not substituted",
          resolver.quote("XAUUSD") is None, str(resolver.quote("XAUUSD")))

    check("candles for pinned gold are not substituted",
          resolver.candles("XAUUSD", "M15") == [],
          str(resolver.candles("XAUUSD", "M15")[:2]))

    check("the timeframes offered for gold reflect that too",
          resolver.available_timeframes("XAUUSD") == [],
          str(resolver.available_timeframes("XAUUSD")))

    # ---- recovery ---------------------------------------------
    #
    # Re-checked for real, not asserted from reading the code: the
    # terminal path is restored and the live lookup is asked again.
    config.MT5_TERMINAL_PATH = saved_path
    resolver._mt5_connected = saved_connected
    resolver._last_recheck = None

    started = time.time()
    recovered = resolver.get_provider_for_live("XAUUSD")
    elapsed = time.time() - started

    check("gold recovers when the terminal comes back",
          recovered is not None and recovered.name == "mt5",
          str(recovered))

    check("  ...without a restart or a manual reset",
          elapsed < 30, f"took {elapsed:.1f}s")

    check("  ...and says it is the required source",
          "required source" in resolver.reason_for("XAUUSD"),
          resolver.reason_for("XAUUSD"))

    live_quote = resolver.quote("XAUUSD")

    check("  ...and quotes flow again",
          bool(live_quote) and live_quote.get("bid") is not None,
          str(live_quote)[:120])

    # ---- re-check is bounded, not a hot loop ------------------
    #
    # Counted rather than timed. Timing a fast operation measures the
    # clock; counting the re-resolves measures the throttle, which is
    # the thing actually under test.
    calls = {"n": 0}

    resolver._mt5_connected = lambda: False
    resolver._assignment = {}
    resolver._last_recheck = None

    real_resolve = resolver.resolve

    def counting(force=False):
        calls["n"] += 1

        return real_resolve(force=force)

    resolver.resolve = counting

    try:
        for _ in range(10):
            resolver.get_provider_for_live("XAUUSD")

        # get_provider_for_live calls get_provider_for first, which
        # calls resolve() when the map is empty. That first resolve is
        # the baseline; the throttle is what it does not repeat.
        check("ten lookups cause one re-resolve, not ten",
              calls["n"] == 2,
              f"{calls['n']} re-resolves for 10 lookups "
              f"(1 baseline + 1 throttled)")

        # Expire the interval and confirm exactly one more happens.
        resolver._last_recheck = (
            time.monotonic() - config.PROVIDER_RECHECK_SECONDS - 1
        )

        resolver.get_provider_for_live("XAUUSD")

        check("and exactly one more once the interval has passed",
              calls["n"] == 3, f"{calls['n']} re-resolves")

    finally:
        resolver.resolve = real_resolve

    check("the interval is configured and positive",
          config.PROVIDER_RECHECK_SECONDS > 0)

finally:
    config.MT5_TERMINAL_PATH = saved_path
    resolver._mt5_connected = saved_connected
    resolver.reset()


# ============================================================
section("6. THE GATE REFUSES AN ENTRY")
# ============================================================

analysis = {
    "canonical": "XAUUSD",
    "provider": "mt5",
    "quote": quote_at(5),
    "timeframes": {
        "M15": {"signal": "BULLISH", "bias": "BULLISH", "score": 70},
    },
}

check("a healthy analysis passes",
      provenance.gate(analysis, now=NOW) is True, str(analysis)[:150])

check("gold from Yahoo is refused at the gate",
      provenance.gate({**analysis, "provider": "yahoo"}, now=NOW) is False)

check("a stale quote is refused at the gate",
      provenance.gate({**analysis, "quote": quote_at(600)}, now=NOW)
      is False)

check("a quote with no timestamp is refused at the gate",
      provenance.gate(
          {**analysis, "quote": {"bid": 4195.0, "ask": 4195.1}}, now=NOW
      ) is False)

check("no quote at all is refused at the gate",
      provenance.gate({**analysis, "quote": None}, now=NOW) is False)

check("a setup timeframe with no data is refused at the gate",
      provenance.gate(
          {**analysis, "timeframes": {"M15": {"signal": "NO DATA"}}},
          now=NOW,
      ) is False)

check("a missing analysis is refused",
      provenance.gate(None, now=NOW) is False)

check("an analysis carrying an error is refused",
      provenance.gate({"canonical": "XAUUSD", "error": "fetch failed"},
                      now=NOW) is False)

# An unpinned instrument is not gated on provider identity.
check("an unpinned instrument passes on Yahoo",
      provenance.gate({**analysis, "canonical": "EURUSD",
                       "provider": "yahoo"}, now=NOW) is True)


# ============================================================
section("7. THE GATE IS ON THE ENTRY PATH")
# ============================================================

from core import signals as signals_module

# A signal strong enough to trade if anything let it through.
STRONG = {
    "canonical": "XAUUSD",
    "provider": "yahoo",
    "broker_symbol": "GC=F",
    "quote": quote_at(5),
    "overall": {"score": 95, "bias": "BULLISH", "agreement": "ALL"},
    "timeframes": {
        "M15": {"signal": "BULLISH", "bias": "BULLISH", "score": 90,
                "indicators": {"atr": {"value": 4.0}}},
    },
    "key_levels": {"support": {"price": 4175.0},
                   "resistance": {"price": 4230.0}},
}

plan = signals_module.build_signal_plan(STRONG)

check("a strong signal on a substituted provider is BLOCKED",
      plan["decision"] == "BLOCKED", str(plan)[:200])

check("  ...despite scoring 95",
      plan["score"] >= 90, str(plan.get("score")))

check("  ...and no plan was produced", plan["plan"] is None)

check("  ...and the reason names the substitution",
      any("yahoo" in reason for reason in plan["reasons"]),
      str(plan["reasons"]))

check("  ...with the full verdict attached for the dashboard",
      plan.get("provenance", {}).get("ok") is False,
      str(plan.get("provenance"))[:160])

check("  ...naming which question was answered no",
      plan.get("provenance", {}).get("provider", {}).get("ok") is False)

# And the gate does not refuse a legitimate signal for the wrong
# reason - which is what would make it a gate to be worked around.
healthy_strong = {**STRONG, "provider": "mt5",
                  "broker_symbol": "XAUUSDz"}

plan = signals_module.build_signal_plan(healthy_strong)

check("the same signal from MT5 is not blocked by provenance",
      plan["decision"] != "BLOCKED"
      or not any("pinned" in reason or "provenance" in reason.lower()
                 for reason in plan["reasons"]),
      f"{plan['decision']}: {plan['reasons']}")

check("  ...whatever else decided it is reported honestly",
      plan["reasons"] or plan["decision"] != "WAIT",
      f"{plan['decision']}: {plan['reasons']}")


# ============================================================
section("7b. THE TWO PAYLOAD SHAPES AGREE")
# ============================================================
#
# Found by running the gate against the live feed rather than against
# fixtures. data/fetcher.full_instrument and analysis.analyse_instrument
# produce different shapes, and the gate was reading them as if they
# were the same one.
#
# A fetcher bundle carries:
#     candles     the raw series
#     timeframes  every timeframe the provider SUPPORTS (ten for MT5)
#
# An analysis dict carries:
#     timeframes  analysed summaries, and no raw candles at all
#
# Reading `timeframes` off a bundle as "the ones the scan runs on"
# asked the gate to check six timeframes the scan never requested,
# found no candles for them, and refused the whole instrument on a
# healthy feed. gate() disagreed with check() on that same input.
#
# A gate that cries wolf on good data gets switched off, and then it
# catches nothing. So both are pinned here.

bundle_shape = {
    "canonical": "XAUUSD",
    "provider": "mt5",
    "quote": quote_at(5),
    # What MT5 actually offers - ten, not four.
    "timeframes": ["M5", "M15", "M30", "M45", "H1", "H2", "H4", "H6",
                   "D1", "W1"],
    "candles": {tf: candles(timeframe=tf) for tf in config.SCAN_TIMEFRAMES},
}

verdict = provenance.check(bundle_shape, now=NOW)

check("a fetcher bundle over a healthy feed passes",
      verdict["ok"] is True, str(verdict["reasons"])[:200])

check("  ...and only the scan's own timeframes were checked",
      set(verdict["candles"]["per_timeframe"])
      == set(config.SCAN_TIMEFRAMES),
      str(sorted(verdict["candles"]["per_timeframe"])))

check("  ...not everything the terminal merely offers",
      not {"M2", "M3", "M45", "H2", "H6", "W1"}
      & set(verdict["candles"]["per_timeframe"]),
      str(sorted(verdict["candles"]["per_timeframe"])))

# An analysis dict has no raw candles. That must be reported as "not
# checked here", never as a failure - a false refusal on good data is
# how a safety gate gets disabled.
analysis_shape = {
    "canonical": "XAUUSD",
    "provider": "mt5",
    "quote": quote_at(5),
    "timeframes": {
        tf: {"signal": "BULLISH", "bias": "BULLISH", "score": 60}
        for tf in config.SCAN_TIMEFRAMES
    },
}

verdict = provenance.check(analysis_shape, now=NOW)

check("an analysis dict is not refused for having no raw candles",
      verdict["ok"] is True, str(verdict["reasons"])[:200])

check("  ...and says plainly that the series were not re-inspected",
      verdict["candles"].get("checked") is False,
      str(verdict["candles"]))

# The two must not contradict each other on the same healthy input.
bundle_verdict = provenance.check(bundle_shape, now=NOW)
analysis_verdict = provenance.check(analysis_shape, now=NOW)

check("gate() and check() agree on the same healthy feed",
      provenance.gate(analysis_shape, now=NOW)
      == analysis_verdict["ok"] == bundle_verdict["ok"] is True,
      f"gate={provenance.gate(analysis_shape, now=NOW)} "
      f"analysis={analysis_verdict['ok']} bundle={bundle_verdict['ok']}")

# A substituted provider is visible to BOTH shapes - it is a field on
# the payload either way - so both must refuse it.
bad_analysis = dict(analysis_shape)
bad_bundle = dict(bundle_shape)

bad_analysis["provider"] = "yahoo"
bad_bundle["provider"] = "yahoo"

check("both shapes refuse a substituted provider",
      provenance.check(bad_analysis, now=NOW)["ok"] is False
      and provenance.check(bad_bundle, now=NOW)["ok"] is False,
      f"analysis={provenance.check(bad_analysis, now=NOW)['ok']} "
      f"bundle={provenance.check(bad_bundle, now=NOW)['ok']}")

# Raw-candle staleness is a DIFFERENT property, and it is only
# observable where the raw candles are. An analysis dict cannot see it,
# by construction - it does not carry the series. That is a real limit
# of what the analysis-shape check can assert, not a disagreement, and
# it is stated in the module rather than papered over.
stale_bundle = dict(bundle_shape)
stale_bundle["candles"] = {
    tf: candles(timeframe=tf, corrupt="stale")
    for tf in config.SCAN_TIMEFRAMES
}

check("the bundle shape refuses a series that stopped",
      provenance.check(stale_bundle, now=NOW)["ok"] is False)

check("  ...and the analysis shape cannot contradict it, "
      "because it holds no series",
      provenance.check(analysis_shape, now=NOW)["candles"]["checked"]
      is False)


# ============================================================
section("7c. A MISSING TIMEFRAME IS A FAULT, NOT AN ABSENCE")
# ============================================================

# Different from "the provider supports D1 and we did not ask for it".
# This is: the scan asked, and nothing came back.
partial = dict(bundle_shape)
partial["candles"] = {
    tf: candles(timeframe=tf) for tf in ("M5", "M1")   # H1 and M15 absent
}

verdict = provenance.check(partial, now=NOW)

check("a timeframe the scan needs, and did not get, refuses",
      verdict["ok"] is False, str(verdict["reasons"])[:200])

missing_text = " ".join(verdict["reasons"])

# H4 is no longer scanned, so the two the engine needs and did not get
# are H1 and M15. Naming H4 would assert on a timeframe it never asks
# for, and the check would pass for the wrong reason.
check("  ...naming which one is missing",
      "H1" in missing_text and "M15" in missing_text, missing_text)

check("  ...and calling it a feed fault, not an opinion",
      "fault" in missing_text, missing_text)

emptied = dict(bundle_shape)
emptied["candles"] = dict(bundle_shape["candles"])
emptied["candles"]["M15"] = []

verdict = provenance.check(emptied, now=NOW)

check("a requested timeframe that comes back empty refuses",
      verdict["ok"] is False, str(verdict["reasons"])[:200])

check("  ...rather than being read as a flat series",
      "came back empty" in " ".join(verdict["reasons"]),
      " ".join(verdict["reasons"]))

check("no candles at all refuses",
      provenance.check(
          {**bundle_shape, "candles": {}}, now=NOW
      )["ok"] is False)


# ============================================================
section("8. NOTHING HERE CAN PLACE AN ORDER")
# ============================================================

import ast

for path, forbidden in (
    (ROOT / "data" / "provenance.py",
     ("order_send", "open_position", "core.signals", "execution.")),
    (ROOT / "providers" / "resolver.py",
     ("order_send", "open_position", "core.signals", "execution.")),
):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))

    calls = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func

            if isinstance(node.func, ast.Attribute):
                calls.add(func.attr)

            elif isinstance(func, ast.Name):
                calls.add(func.id)

    leaks = sorted(calls & set(forbidden))

    check(f"{path.name} calls nothing that can trade",
          not leaks, str(leaks))


# ---- the gate cannot open a gate of its own -----------------

source = (ROOT / "data" / "provenance.py").read_text(encoding="utf-8-sig")

check("the provenance gate writes no configuration",
      "config.REQUIRED_PROVIDERS =" not in source
      and "REQUIRED_PROVIDERS =" not in source,
      "it reads the pin, never sets it")

check("it does not disable any existing gate",
      "MARGIN_GATE_ENABLED = False" not in source
      and "MT5_ENABLED" not in source
      and "ALLOW_LIVE" not in source,
      "no live-trading or gate-disabling switch is touched")

tree = ast.parse(source)

assigned = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Attribute):
                assigned.add(target.attr)

check("it assigns nothing on the config module",
      not (assigned & {"MT5_ENABLED", "MARGIN_GATE_ENABLED",
                       "REQUIRED_PROVIDERS", "TRADING_ENABLED"}),
      str(sorted(assigned & {"MT5_ENABLED", "MARGIN_GATE_ENABLED"})))


# ============================================================
section("9. THE SAFETY SWITCHES ARE UNCHANGED")
# ============================================================

check("MT5_ENABLED is still False", config.MT5_ENABLED is False)

check("live trading is still refused",
      config.ALLOW_LIVE_ACCOUNT is False)

check("contest accounts are still refused",
      config.ALLOW_CONTEST_ACCOUNT is False)

from providers import platform_gate

live_answer = platform_gate.may_submit_live_order()

may_submit = (
    live_answer[0] if isinstance(live_answer, tuple)
    else live_answer
)

check("may_submit_live_order is still False",
      may_submit is False, str(live_answer))

check("the pin is a data requirement, not a trading permission",
      provenance.required_providers("XAUUSD") == ["mt5"]
      and not any("order" in str(name).lower()
                  for name in provenance.required_providers("XAUUSD")),
      str(provenance.required_providers("XAUUSD")))


# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)
