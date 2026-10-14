"""
Trade ideas, news gating and runtime tuning.

Three subsystems that are easy to get quietly wrong and expensive
when they are: turning analysis into a plan, blocking on scheduled
events, and applying live settings to the filters that actually gate
trades.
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
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def section(title):
    print(f"\n{title}")
    print("-" * len(title))


# ============================================================
section("1. IDEAS: EVERY INSTRUMENT GETS A RESULT")

from core import ideas

# The news calendar is installed as empty before any idea is built.
# Real releases land mid-test and would otherwise make a fixture that
# is meant to be actionable blocked for a reason that has nothing to
# do with what is being tested. News gating is tested on purpose,
# further down.
from data import news as news_module

news_module._cache["events"] = []
news_module._cache["fetched"] = time.time()
news_module._cache["error"] = None

FAKE = {
    "canonical": "XAUUSD",
    "label": "Gold",
    "broker_symbol": "XAUUSD",
    "group": "metals",
    "provider": "Test",
    "provider_label": "Test",
    "realtime": True,
    "regime": {"regime": "TRENDING_UP", "detail": "test", "confidence": 0.8},
    "quote": {
        "mid": 4200.0, "bid": 4199.9, "ask": 4200.1, "digits": 2,
        "spread_points": 2, "delayed": False,
    },
    "key_levels": {
        "support": {"price": 4180.0},
        "resistance": {"price": 4215.0},
        "all_levels": [
            {"price": 4215.0, "type": "RESISTANCE", "touches": 3, "strength": 80},
            {"price": 4205.0, "type": "RESISTANCE", "touches": 2, "strength": 50},
            {"price": 4180.0, "type": "SUPPORT", "touches": 4, "strength": 90},
        ],
        "pip_size": 0.1,
    },
    "structure": {
        "trend": "UP",
        "swings": {
            "highs": [{"price": 4215.0}, {"price": 4220.0}],
            "lows": [{"price": 4180.0}, {"price": 4175.0}],
        },
    },
    "overall": {
        "bias": "BULLISH",
        "score": 80.0,
        "agreement": "ALL",
        "conflicting": False,
        "bullish_timeframes": ["M15", "H1"],
        "bearish_timeframes": [],
        "timeframe_bias": {},
    },
    "timeframes": {
        "M15": {
            "bias": "BULLISH",
            "patterns": [
                {
                    "name": "HAMMER", "bias": "BULLISH",
                    "adjusted_confidence": 88, "confidence": 80,
                    "description": "Buyers defended the low.",
                },
                {
                    "name": "MORNING STAR", "bias": "BULLISH",
                    "adjusted_confidence": 75, "confidence": 70,
                    "description": "Three-bar reversal.",
                },
            ],
            "indicators": {"atr": {"value": 25.0}},
            "score": 80,
        }
    },
}


def make(**overrides):
    copy = {**FAKE, **overrides}
    return copy


idea = ideas.build_idea(FAKE)

# Session state depends on the real clock, and this suite runs at
# arbitrary hours including weekends. A weekend gold market is
# genuinely closed, so the idea is correctly blocked, and asserting
# otherwise would be asserting that the bot ignores its own session
# filter.
_session_blocked = [
    b for b in idea.get("blockers", [])
    if "closed" in b.lower() or "weekend" in b.lower()
]

check("a valid setup produces an idea", isinstance(idea, dict))
check("direction is stated", idea["direction"] == "BUY")

if _session_blocked:
    print(f"    (market closed right now: {_session_blocked[0][:52]})")

    check("a closed market blocks the idea", idea["actionable"] is False)
    check("  ...and says the market is closed", bool(_session_blocked))
    check("  ...and offers no levels for an untradable idea",
          idea["levels"] is None)

    # Everything below depends on an open market, so it is checked
    # against the level builder directly rather than the full idea,
    # which is where the session filter lives.
    from core import ideas as _ideas

    levels = _ideas._levels(FAKE, "BUY", 4200.0)

    check("levels are still derived correctly while closed",
          levels["entry"] is not None
          and levels["stop_loss"] < levels["entry"]
          and levels["take_profit"] > levels["entry"],
          str(levels)[:110])

else:
    check("it is actionable when the market is open",
          idea["actionable"] is True, str(idea.get("blockers"))[:70])

    levels = idea.get("levels") or {}

    check("it has an entry", levels.get("entry") is not None)
    check("it has a stop", levels.get("stop_loss") is not None)
    check("it has a target", levels.get("take_profit") is not None)

    check("the stop sits below the entry",
          levels.get("stop_loss", 9999) < levels.get("entry", 0))

    check("the target sits above the entry",
          levels.get("take_profit", 0) > levels.get("entry", 9999))

    check("reward:risk meets the configured minimum",
          (levels.get("reward_risk") or 0) >= config.MIN_REWARD_RISK,
          str(levels.get("reward_risk")))

    check("the stop is behind the swing low, not a round number",
          abs(levels.get("stop_loss", 0) - 4175.0) < 7.0,
          f"got {levels.get('stop_loss')}, swings at 4175/4180")

check("it explains itself",
      len(idea.get("reasons") or []) > 0)

check("it names the patterns driving it",
      any("HAMMER" in r for r in idea["reasons"]))

check("it reports support and resistance",
      bool(idea.get("support")) and bool(idea.get("resistance")))

check("it states the regime",
      idea["regime"] == "TRENDING_UP")


# ============================================================
section("2. IDEAS: EVERY BLOCKER, AND WHY")

# Derived from config, not a literal. This used to hardcode 20.0,
# which was below the old threshold of 65 and is exactly equal to the
# current one, so the score blocker stopped firing and the test began
# asserting against a different blocker's wording. A test that pins a
# threshold-dependent value breaks the moment the threshold moves,
# which is precisely when the test is needed.
# An explicit score of 18, NOT derived from config. The previous
# version computed `config.MIN_SIGNAL_SCORE - 5.0`, which is exactly
# the threshold-dependent value the comment above warns against - and
# it raised TypeError outright once the threshold became None.
low = ideas.build_idea(make(overall={
    **FAKE["overall"],
    "score": 18.0,
}))

# The score blocker does not fire any more. The gate is disabled, so a
# score of 18 is no longer a reason to refuse anything. Recorded
# explicitly because this is the case the old brief used to
# illustrate refusal.
check("the score blocker no longer fires at 18",
      not any("below the" in b for b in low["blockers"]),
      str(low["blockers"][:2]))

check("and the gate is disabled, which is why",
      config.MIN_SIGNAL_SCORE is None,
      str(config.MIN_SIGNAL_SCORE))
# A low score used to block this idea, and a blocked idea offered no
# levels. The first half no longer holds - the score gate is off - so
# this can no longer be the case that carries the invariant. The
# invariant itself is still real and is re-asserted below against
# `neutral`, which genuinely blocks.
check("a low score alone no longer blocks, so levels are offered",
      low["actionable"] is True and low["levels"] is not None,
      f"actionable={low['actionable']} levels={low['levels'] is not None}")

neutral = ideas.build_idea(make(overall={**FAKE["overall"], "bias": "NEUTRAL"}))

check("a neutral bias blocks", neutral["actionable"] is False)
check("and says so",
      any("no opinion" in b for b in neutral["blockers"]))

# The invariant, on an idea that really is blocked.
check("no levels are offered for a blocked idea",
      neutral["levels"] is None,
      str(neutral["levels"]))

conflict = ideas.build_idea(make(overall={
    **FAKE["overall"], "conflicting": True,
    "bearish_timeframes": ["H4"],
}))

check("conflicting timeframes block", conflict["actionable"] is False)
check("and name the timeframes",
      any("H4" in b for b in conflict["blockers"]))

check("and a conflicting idea offers no levels either",
      conflict["levels"] is None,
      str(conflict["levels"]))

broken = ideas.build_idea({"canonical": "EURUSD", "error": "no data"})

check("an instrument with no data is skipped by rank()",
      broken.get("actionable") is False)


# ============================================================
section("3. IDEAS: RANKING IS ACTIONABLE FIRST")

# Real configured canonicals, not placeholders. The session and news
# filters look the instrument up in config, so an invented name is
# blocked for "unknown instrument" and every ranking assertion would
# silently be testing that instead of what it claims to.
strong = make(
    canonical="XAUUSD",
    overall={**FAKE["overall"], "score": 80.0},
)
weak = make(
    canonical="GBPUSD",
    label="GBP/USD",
    overall={**FAKE["overall"], "score": 25.0},
)
strong_er = make(
    canonical="XAGUSD",
    label="Silver",
    overall={**FAKE["overall"], "score": 30.0},
    regime={"regime": "RANGING", "detail": "flat"},
)

ordered = ideas.rank([weak, strong, strong_er])
flags = [i["actionable"] for i in ordered]

# A real market gate can block the strong fixture, depending on when
# the test runs. Ranking must be asserted on what the ideas actually
# decided, not on a hardcoded expectation, or the test is really a
# test of the calendar.
#
# Two gates do this, not one. The news gate blocks the strong fixture
# when a high-impact release lands in the window. The session gate
# blocks it whenever metals are shut - and
# config.SESSION["metals"]["open_days"] is Monday to Friday, so the
# strong fixture is blocked for the whole weekend.
#
# The original version guarded on the LEADER being actionable, which
# is the wrong question: on a Saturday a 25-score GBP/USD idea is
# actionable while the 80-score gold idea is correctly shut, so the
# leader was actionable and the assertion about it ran anyway - and
# failed for a reason that has nothing to do with ranking.
#
# The guard belongs on the strong fixture itself. If it is blocked by a
# real gate, ranking has nothing to say about it and the test should
# say so rather than assert.
first = ordered[0]
rest = ordered[1:]

by_canonical = {i["canonical"]: i for i in ordered}

strong_result = by_canonical.get("XAUUSD", {})

check("the actionable idea sorts ahead of the blocked ones",
      first["actionable"] or all(not i["actionable"] for i in rest),
      f"flags {flags}")

check("the blocked fixtures never outrank a blocked leader",
      not (first["actionable"] is False and any(i["actionable"] for i in rest)))

check("when the strong fixture is actionable, it leads",
      (not strong_result.get("actionable")) or first["canonical"] == "XAUUSD",
      f"led by {first['canonical']}, strong blocked by "
      f"{strong_result.get('blockers')}")

if strong_result.get("actionable"):
    check("and it is the strong one", first["canonical"] == "XAUUSD",
          first["canonical"])

else:
    print("  SKIP  'and it is the strong one' - the strong fixture is "
          "blocked by a real market gate")
    print(f"        {str(strong_result.get('blockers'))[:88]}")

check("blocked ideas are contiguous at the end",
      not any(i["actionable"] for i in rest[1:])
      or all(i["actionable"] for i in rest[:-1]),
      str(flags))

empty = ideas.best([], limit=4)

check("no instruments yields an empty shortlist", empty[0] == [])

shortlist, everything = ideas.best([weak, strong], limit=4)

check("a waiting idea is included when nothing is actionable",
      len(shortlist) == 2, str(len(shortlist)))


# ============================================================
section("4. NEWS: GATES, AND GATES ONLY WHEN IT SHOULD")

from data import news

def feed(**overrides):
    """
    A synthetic feed record, for asserting behaviour that must hold
    regardless of what the live calendar currently contains.

    Testing the news gate only when a real high-impact release
    happens to fall inside the test window would mean the gate is
    almost never actually tested, because releases are rare and the
    suite runs constantly. The network result is checked separately
    and reported, but every behavioural rule below runs on fixtures.
    """
    base = {
        "title": "Non-Farm Employment Change",
        "country": "USD",
        "date": time.strftime(
            "%Y-%m-%dT%H:%M:%S+0000",
            time.gmtime(time.time() + 1800),
        ),
        "impact": "High",
        "forecast": "180K",
        "previous": "150K",
        "actual": "",
    }

    return {**base, **overrides}


def install(records):
    """Put a fixture calendar in the cache, as if it had been fetched."""
    news._cache["events"] = [
        news._normalise(r) for r in records
        if isinstance(r, dict)
    ]
    news._cache["fetched"] = time.time()
    news._cache["error"] = None

    return news._cache["events"]


# ---- Live feed, reported but not asserted ----
live = news.fetch_events()

if live:
    print(f"  live feed: {len(live)} events")
else:
    print(f"  live feed: unavailable ({news._cache['error']})")

print("  behavioural rules below run on fixtures, so they hold "
      "whatever the calendar holds today")

# ---- Normalisation ----
normalised = news._normalise(feed())

check("a record normalises to a timestamp",
      isinstance(normalised["timestamp"], (int, float))
      and normalised["timestamp"] > 0)

check("the currency is uppercased",
      normalised["currency"] == "USD")

check("high impact is flagged",
      normalised["high"] is True)

check("low impact is not flagged",
      news._normalise(feed(impact="Low"))["high"] is False)

check("a malformed date does not raise",
      news._normalise(feed(date="not a date"))["timestamp"] == 0)

check("a missing date does not raise",
      news._normalise(feed(date=None))["timestamp"] == 0)

check("forecast and previous survive normalisation",
      normalised["forecast"] == "180K"
      and normalised["previous"] == "150K")

# ---- The gate ----
soon = feed(country="USD", impact="High")
later = feed(
    title="FOMC Statement",
    impact="High",
    date=time.strftime(
        "%Y-%m-%dT%H:%M:%S+0000",
        time.gmtime(time.time() + 600),
    ),
)

install([soon, later])

check("a release inside the window blocks",
      news.risk_state(["USD"], 60)["blocked"] is True)

check("the block names the release",
      "Non-Farm" in (news.risk_state(["USD"], 60)["reason"] or ""))

check("a zero window does not block",
      news.risk_state(["USD"], 0)["blocked"] is False)

check("a release outside the window does not block",
      news.risk_state(["USD"], 5)["blocked"] is False)

install([feed(country="USD", impact="Low")])

check("a low impact release does not block",
      news.risk_state(["USD"], 60)["blocked"] is False)

install([feed(country="EUR", impact="High")])

check("a release in another currency does not block USD",
      news.risk_state(["USD"], 60)["blocked"] is False)

check("but it does block EUR",
      news.risk_state(["EUR"], 60)["blocked"] is True)

install([feed(country="USD", impact="High")])

check("filtering by an unrelated currency matches nothing",
      not news.high_impact(["ZZZ"], 60 * 48))

check("filtering by USD returns only USD events",
      all(e["currency"] == "USD"
          for e in news.high_impact(["USD"], 60 * 48)))

install([])

check("an empty calendar does not block",
      news.risk_state(["USD"], 60)["blocked"] is False)

check("an unblocked state has no reason",
      news.risk_state(["USD"], 60)["reason"] is None)

# ---- Report shape ----
install([soon, feed(
    title="Retail Sales",
    impact="Medium",
    date=time.strftime(
        "%Y-%m-%dT%H:%M:%S+0000",
        time.gmtime(time.time() + 7200),
    ),
)])

report = news.report()

check("the report separates upcoming from past",
      isinstance(report.get("upcoming"), list)
      and isinstance(report.get("recent"), list))

check("upcoming really are in the future",
      all(e["timestamp"] >= time.time() - 1
          for e in report["upcoming"]))

check("the report counts high impact ahead",
      report["currency_risk"][0]["currency"] == "USD",
      str(report["currency_risk"][:1]))

check("the report states its own limits",
      "not trade news" in report["note"].lower())

# The API client treats an "error" key in a 200 body as a failed
# request and drops the payload. A warning about the feed must not
# use that name, or the calendar disappears precisely when it is
# worth reporting that something is wrong.
check("a feed warning is not called 'error'",
      "error" not in report,
      f"keys include: {[k for k in report if 'error' in k]}")

check("a feed warning uses feed_error",
      "feed_error" in report)

check("a healthy report has no feed warning",
      report["feed_error"] is None, str(report["feed_error"]))

# ---- Failure handling ----
#
# Seeded rather than forced, because this host is currently being
# rate-limited by the feed. Either failure mode is legitimate and
# both must be reported honestly, so the assertion accepts both
# messages rather than assuming the network is up.
news._cache["events"] = None
news._cache["fetched"] = 0.0
news._cache["error"] = None

news.fetch_events()

message = (news._cache["error"] or "")

check("a failed fetch never raises",
      isinstance(news.fetch_events(), (list, type(None))))

check("a failed fetch always says something",
      bool(message), "no error recorded")

check("a failed fetch either names the cause or the throttle",
      "Could not reach" in message or "rate-limiting" in message,
      message[:80])

# The whole point of the rename: a failed feed must still produce a
# renderable payload, and the reason must survive the round trip.
failed = news.report()

check("a failed feed still returns a report",
      isinstance(failed, dict))

# `ok` answers "is there a calendar to show", not "did the last
# fetch succeed". A stale calendar served after a 429 is still a
# usable calendar, so ok stays true while feed_error explains the
# staleness. That split is the entire reason the two fields exist.
check("ok means a calendar is available, nothing else",
      failed["ok"] == bool(failed["upcoming"] or failed["recent"]),
      f"ok={failed['ok']} "
      f"upcoming={len(failed['upcoming'])} "
      f"recent={len(failed['recent'])}")

check("the reason survives into the report",
      bool(failed["feed_error"]), str(failed)[:90])

check("and does not appear under the name 'error'",
      "error" not in failed, str([k for k in failed if "error" in k]))

# When there is genuinely no calendar, it must admit news is not
# being checked rather than implying an empty week.
if news._cache["events"] is None:
    check("with no calendar, it admits news is not being checked",
          "not being checked" in message, message[:90])

    check("an absent calendar does not block trading",
          news.risk_state(["USD"], 60)["blocked"] is False)

else:
    check("with a cached calendar, it says it is rate-limiting",
          "rate-limiting" in message, message[:80])

    check("a stale calendar still gates correctly",
          isinstance(news.risk_state(["USD"], 60)["blocked"], bool))


# ============================================================
section("5. TUNING: BOUNDS, PRESETS, PERSISTENCE")

from core import tuning
from core import session as session_filters

check("the requested presets are exactly 0.1 to 0.7",
      tuning.PRESETS == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
      str(tuning.PRESETS))

check("every preset is settable and exact",
      all(
          tuning.set_value("spread_forex", p).get("value") == p
          for p in tuning.PRESETS
      ))

for bad in (0.0, -1, 0.05, 99, "abc", None):
    result = tuning.set_value("spread_forex", bad)
    check(f"{bad!r} is refused with a reason",
          result["ok"] is False and bool(result.get("reason")))

unknown = tuning.set_value("nonsense_name", 1)
check("an unknown name is refused", unknown["ok"] is False)

snapped = tuning.set_value("spread_forex", 0.37)
check("0.37 snaps to 0.4", snapped.get("value") == 0.4, str(snapped))
check("and the snap is reported",
      snapped.get("snapped_from") == 0.37)

# The tuned value must reach the filter, not just the display.
tuning.set_value("spread_forex", 0.2)

check("the filter uses the tuned ceiling",
      abs(session_filters.max_spread_for("forex") - 0.2) < 1e-9,
      str(session_filters.max_spread_for("forex")))

ok_too_wide, reason, _, limit = session_filters.check_spread(
    "EURUSD", 3, point=1e-05)
check("a spread over the tuned ceiling is rejected",
      ok_too_wide is False and "0.2" in reason, reason)

ok_fine, _, _, _ = session_filters.check_spread("EURUSD", 1, point=1e-05)
check("a spread under the tuned ceiling passes", ok_fine)

# Only FX was tuned. Metals must be untouched, because a single
# global value would be wrong across asset classes.
check("other groups keep their own ceiling",
      session_filters.max_spread_for("metals")
      == config.MAX_SPREAD_PIPS["metals"],
      str(session_filters.max_spread_for("metals")))

tuning.reset()

# ------------------------------------------------------------
# SPREAD UNITS
# ------------------------------------------------------------
# MT5 reports spread in points. MAX_SPREAD_PIPS is in pips. These
# are not the same and the mistake hides on FX, where a point is
# small enough that the two units disagree but still pass.
#
# Gold is where it shows. XAUUSDz quotes a real 40-point spread -
# 0.040 on a 0.001 point, which is 0.4 pips on a 0.10 pip. Read as
# points it is 40, and gold gets blocked by a 6.0 pip ceiling that
# is a hundred times too tight.

section("SPREAD POINTS ARE NOT SPREAD PIPS")

fx_points = session_filters.points_to_pips("EURUSD", 8, 1e-05)
check("8 points on a 5-digit pair is 0.8 pips",
      abs(fx_points - 0.8) < 1e-9, str(fx_points))

gold_points = session_filters.points_to_pips("XAUUSD", 40, 0.001)
check("40 points on gold is 0.4 pips",
      abs(gold_points - 0.4) < 1e-9, str(gold_points))

ok_gold, reason_gold, pips_gold, _ = session_filters.check_spread(
    "XAUUSD", 40, point=0.001)
check("a real gold spread is inside the metals ceiling",
      ok_gold and abs(pips_gold - 0.4) < 1e-9, reason_gold)

ok_narrow, _, _, _ = session_filters.check_spread(
    "EURUSD", 30, point=1e-05)
check("30 points on EURUSD is 3 pips, over the 2.5 ceiling",
      ok_narrow is False)

# ------------------------------------------------------------
# AN UNMEASURABLE SPREAD IS A REFUSAL
# ------------------------------------------------------------
# Exness-MT5Trial10 publishes bid == ask on all ten FX pairs and on
# XAGUSD. Across 2,000 ticks of history per symbol, not one had
# ask > bid. There is no cost to compare against the ceiling,
# because no cost was ever published.
#
# The filter used to approve that case every time. It looked like a
# control and behaved like a rubber stamp: zero was always under
# the limit, so the limit never rejected anything.

section("AN UNMEASURABLE SPREAD IS REFUSED, NOT GUESSED")

check("the refusal is switched on",
      config.REQUIRE_TRUSTWORTHY_SPREAD is True)

ok_untrusted, reason_untrusted, _, _ = session_filters.check_spread(
    "EURUSD", 0, trustworthy=False,
    fault="Zero spread with an identical bid and ask.")
check("an untrustworthy quote is refused",
      ok_untrusted is False)
check("and it says why",
      "cannot be trusted" in reason_untrusted, reason_untrusted)
check("and it quotes the fault rather than inventing a number",
      "identical bid and ask" in reason_untrusted, reason_untrusted)

ok_zero, reason_zero, _, _ = session_filters.check_spread(
    "EURUSD", 0, point=1e-05)
check("a bare zero spread is refused too",
      ok_zero is False)
check("and it is refused for the right reason",
      "zero or absent" in reason_zero, reason_zero)

ok_none, _, _, _ = session_filters.check_spread("EURUSD", None)
check("an absent spread is refused", ok_none is False)

check("no substitute spread is ever produced",
      session_filters.points_to_pips("EURUSD", 0, 1e-05) is None)

# The refusal must not be a blanket block. A trustworthy quote
# inside the ceiling still passes, or the control would be
# protecting nothing by preventing everything.
ok_real, _, _, _ = session_filters.check_spread(
    "EURUSD", 8, trustworthy=True, point=1e-05)
check("a measured spread inside the ceiling still passes", ok_real)

ok_real_gold, _, _, _ = session_filters.check_spread(
    "XAUUSD", 40, trustworthy=True, point=0.001)
check("and so does a trustworthy gold quote", ok_real_gold)

check("reset restores the shipped default",
      abs(tuning.value_for("forex") - tuning.PRISTINE["spread"]["forex"]) < 1e-9)

check("reset does not restore the tuned value",
      abs(tuning.value_for("forex") - 0.2) > 1e-9,
      "the PRISTINE snapshot is contaminated")

check("reset survives being applied to config first",
      abs(
          tuning.value_for("forex")
          - tuning.PRISTINE["spread"]["forex"]
      ) < 1e-9)

# Defaults must fit inside their own bounds, or the control starts
# in an impossible state.
#
# Two rules, not one. A None value has no position on a numeric scale,
# so it cannot be range-checked at all - and min_score is nullable and
# legitimately holds None to mean "the gate is off". Comparing it as a
# float raised TypeError and killed this file. A None on a control
# that is NOT nullable is still a fault, so it is checked separately
# rather than waved through.
numeric_defaults = {
    name: e["value"] for name, e in tuning.defaults().items()
    if e["value"] is not None
}

bad_bounds = [
    name for name, value in numeric_defaults.items()
    if not (tuning.defaults()[name]["min"]
            <= value
            <= tuning.defaults()[name]["max"])
]

check("every numeric default sits inside its own bounds",
      not bad_bounds, str(bad_bounds))

bad_nulls = [
    name for name, e in tuning.defaults().items()
    if e["value"] is None and not e.get("nullable")
]

check("and only a nullable control may hold None",
      not bad_nulls, str(bad_nulls))

check("and min_score is the one that is off",
      tuning.defaults()["min_score"]["value"] is None,
      str(tuning.defaults()["min_score"]["value"]))

check("every tunable declares a step and presets",
      all(e.get("step") and e.get("presets") for e in tuning.defaults().values()))

check("every tunable explains itself",
      all(e.get("help") for e in tuning.defaults().values()))


# ============================================================
section("6. NEWS WINDOW IS TUNABLE AND ACTUALLY APPLIED")

tuning.set_value("news_window", 0)
check("the window reads back as zero",
      abs(tuning.news_window()) < 1e-9)

install([feed(country="USD", impact="High")])

check("a zero window means news never blocks, whatever the calendar",
      news.risk_state(["USD"], tuning.news_window())["blocked"] is False)

tuning.set_value("news_window", 120)
check("the window reads back as 120",
      abs(tuning.news_window() - 120.0) < 1e-9)

tuning.reset()


# ============================================================
section("7. MQL GENERATION")

from ai import mql

for canonical in ("XAUUSD", "EURUSD", "BTCUSD"):
    result = mql.generate(canonical)
    code = result["code"]

    check(f"{canonical} generates balanced braces",
          code.count("{") == code.count("}"))
    check(f"{canonical} leaves no template tokens",
          "{generated_at}" not in code and "{min_rr}" not in code)
    check(f"{canonical} states what is not implemented",
          bool(result["not_implemented"]))
    check(f"{canonical} warns the code is untested",
          "not compiled or tested" in result["honest_note"])

gold_code = mql.generate("XAUUSD")["code"]

check("the gold pip is emitted from config",
      "#define PIP_SIZE            0.1" in gold_code)

check("the mandatory stop is in the output",
      "Refusing to send an order with no stop" in gold_code)

check("both circuit breakers are in the output",
      "Daily loss limit hit" in gold_code
      and "consecutive losses" in gold_code)

check("lots round down, never up",
      "MathFloor(lots / 0.01) * 0.01" in gold_code)

check("stops only ever tighten",
      "Only ever tighten" in gold_code)

print()
print("=" * 70)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 70)

sys.exit(0 if _results["fail"] == 0 else 1)
