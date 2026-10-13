"""
READ-ONLY SESSION OBSERVATION - XAUUSD / Exness demo
====================================================

Everything the bot needs to be confident about before it is allowed to
do anything on the next active session, measured rather than assumed.

Reports, read-only:

    1. provider identity        which feed is answering, and is it MT5
    2. quote freshness          age, timestamp known, and the gate's verdict
    3. completed M15 candle age age since the last CLOSED bar, not the
                                forming one, plus time to the next close
    4. spread                   points, source, trustworthy or not
    5. margin gate              broker figure, both accounts
    6. entry-block reasons      what would stop a trade right now

It places nothing. It changes nothing. It imports the decision path so
it can ask what the decision would be, and it never calls open_position.

    python tools/observe_session.py

With --watch it also samples the feed for N seconds and reports when
ticks resume, which is how a closed market is distinguished from a dead
one by observation rather than by assumption:

    python tools/observe_session.py --watch 180
"""

import argparse
import datetime
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

import config

from data import provenance
from providers import resolver

# Gold on this broker runs Sunday 22:00 UTC to Friday 21:00 UTC.
# Recorded from the terminal's own behaviour, not from a general
# assumption about metals - Exness publishes its own schedule and it is
# the one that matters here.
SESSION_OPEN_UTC = 22          # Sunday, inclusive
SESSION_CLOSE_UTC = 21         # Friday, inclusive
SESSION_OPEN_DAY = 6           # Sunday, matching datetime.weekday()
SESSION_CLOSE_DAY = 4          # Friday


def rule(title):
    print()
    print("=" * 74)
    print(f"  {title}")
    print("=" * 74)


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def stamp(epoch):
    if not epoch:
        return "none"

    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S")


def session_state(when=None):
    """
    Where we are in the gold week, from the broker's real schedule.

    Deliberately written out rather than delegated to
    provenance.market_open(). That function is the thing under
    examination here - see the report - and a measurement that calls
    the thing it is measuring cannot measure it.
    """
    when = when or now_utc()

    day = when.weekday()
    hour = when.hour

    # Friday after the close, and all of Saturday, are shut.
    if day == 5:
        return False, "Saturday - market shut for the weekend"

    if day == 4 and hour >= SESSION_CLOSE_UTC:
        return False, (
            f"Friday {hour:02d}:xx UTC - after the "
            f"{SESSION_CLOSE_UTC:02d}:00 close"
        )

    # Sunday before the open.
    if day == SESSION_OPEN_DAY and hour < SESSION_OPEN_UTC:
        return False, (
            f"Sunday {hour:02d}:xx UTC - opens at "
            f"{SESSION_OPEN_UTC:02d}:00 UTC"
        )

    return True, "session open"


def next_open(when=None):
    """When the next active session starts."""
    when = when or now_utc()

    candidate = when.replace(
        hour=SESSION_OPEN_UTC, minute=0, second=0, microsecond=0
    )

    days_ahead = (SESSION_OPEN_DAY - when.weekday()) % 7

    candidate += datetime.timedelta(days=days_ahead)

    if candidate <= when:
        candidate += datetime.timedelta(days=7)

    return candidate


# ============================================================
# THE SIX MEASUREMENTS
# ============================================================

def observe():
    rule("1. PROVIDER IDENTITY")

    provider = resolver.get_provider_for_live("XAUUSD")
    pinned = provenance.required_providers("XAUUSD")

    provider_name = provider.name if provider else None

    identity = provenance.check_provider("XAUUSD", provider_name)

    print(f"  provider          : {provider_name}")
    print(f"  label             : {provider.label if provider else '-'}")
    print(f"  broker symbol     : "
          f"{provider.broker_symbol('XAUUSD') if provider else '-'}")
    print(f"  resolver reason   : {resolver.reason_for('XAUUSD')}")
    print(f"  pinned to         : {pinned}")
    print(f"  identity gate     : {'PASS' if identity['ok'] else 'REFUSED'}")

    if not identity["ok"]:
        print(f"    -> {identity['reason']}")

    rule("2. QUOTE FRESHNESS")

    quote = resolver.quote("XAUUSD")
    when = now_utc()

    broker_open, broker_reason = session_state(when)

    if quote:
        verdict = provenance.check_quote("XAUUSD", quote, now=when)

        print(f"  bid / ask / mid   : {quote['bid']} / {quote['ask']} / "
              f"{quote['mid']}")
        print(f"  tick time         : {stamp(quote.get('time'))} UTC")
        print(f"  age               : {verdict['age_seconds']}s "
              f"({(verdict['age_seconds'] or 0) / 3600:.1f} hours)")
        print(f"  timestamp known   : {verdict['timestamp_known']}")
        print(f"  gate limit        : {verdict['required']}s")
        print(f"  gate verdict      : "
              f"{'PASS' if verdict['ok'] else 'REFUSED'}")
        print(f"    -> {verdict['reason']}")
    else:
        verdict = None
        print("  NO QUOTE RETURNED")

    print()
    print(f"  --- the two clocks ---")
    print(f"  machine UTC now   : {when.strftime('%Y-%m-%d %H:%M:%S')} "
          f"{when.strftime('%A')}")
    print(f"  broker schedule   : {'OPEN' if broker_open else 'SHUT'} "
          f"({broker_reason})")
    print(f"  provenance says   : "
          f"{'open' if provenance.market_open(when) else 'closed'}")

    agree = broker_open == provenance.market_open(when)

    print(f"  clocks agree      : {agree}")

    if not agree:
        print()
        print("  *** THE GATE DISAGREES WITH THE BROKER'S OWN SCHEDULE ***")

    nxt = next_open(when)
    delta = (nxt - when).total_seconds()

    print()
    print(f"  next session open : {nxt.strftime('%Y-%m-%d %H:%M')} UTC "
          f"({when.strftime('%A')})")
    print(f"  time until open   : {delta / 3600:.1f} hours")

    rule("3. COMPLETED M15 CANDLE AGE")

    series = resolver.candles("XAUUSD", "M15")
    setup_tf = config.TF_ROLES.get("setup", "M15")

    print(f"  setup timeframe   : {setup_tf}")
    print(f"  bars returned     : {len(series)}")

    if series:
        last = series[-1]
        span = 15 * 60

        bar_open = last["time"]
        bar_close = bar_open + span

        age_since_close = when.timestamp() - bar_close

        print(f"  newest bar opens  : {stamp(bar_open)} UTC")
        print(f"  newest bar closes : {stamp(bar_close)} UTC")
        print(f"  age since CLOSED  : {age_since_close / 60:.1f} minutes")
        print(f"  age since OPENING : "
              f"{(when.timestamp() - bar_open) / 60:.1f} minutes")

        limit = max(span * 2, 30 * 60)

        print(f"  staleness limit   : {limit / 60:.0f} minutes "
              f"(two bar lengths)")

        # Which bar is the market currently inside?
        minutes_in = when.timestamp() - bar_open
        offset = minutes_in % span

        next_close = bar_close + (
            span if offset > 0 else 0
        ) if broker_open else None

        if broker_open:
            remaining = next_close - when.timestamp()

            print(f"  current bar opened: {int(minutes_in // span)} bars "
                  f"ago, {int(offset // 60)}m into a 15m bar")
            print(f"  next M15 close    : {stamp(next_close)} UTC "
                  f"(in {remaining / 60:.1f} min)")
        else:
            print(f"  next M15 close    : not while the market is shut")

        print()
        print(f"  previous 3 closed bars:")
        for row in series[-4:-1]:
            print(f"    opens {stamp(row['time'])}  O={row['open']} "
                  f"H={row['high']} L={row['low']} C={row['close']}")

        structure = f"{len(series)} bars, oldest {stamp(series[0]['time'])}"

        candle_gate = provenance.check_candles(
            "XAUUSD", {setup_tf: series}, required=[setup_tf], now=when
        )

        print()
        print(f"  candle gate       : "
              f"{'PASS' if candle_gate['ok'] else 'REFUSED'}")

        for tf, entry in candle_gate["per_timeframe"].items():
            for problem in entry["problems"]:
                print(f"    {tf}: {problem}")

    rule("4. SPREAD")

    if quote:
        points = quote.get("spread_points")
        book = quote.get("spread_from_book_points")
        width = quote["ask"] - quote["bid"]

        print(f"  spread_points     : {points}")
        print(f"  source            : {quote.get('spread_source')}")
        print(f"  from the book     : {book} points "
              f"({width:.3f} wide)")
        print(f"  trustworthy       : {quote.get('spread_trustworthy')}")
        print(f"  fault             : {quote.get('spread_fault') or 'none'}")

        if points is not None and book is not None:
            print(f"  the two agree     : {points == book}")

        config_spread = config.INSTRUMENTS["XAUUSD"].get("spread_pips")

        print(f"  config spread_pips: {config_spread} "
              f"({config_spread / 0.1:.0f} points)")

        note = config.INSTRUMENTS["XAUUSD"].get("spread_note", "")

        if note:
            print(f"  note              : {note}")

    rule("5. MARGIN GATE")

    from risk import margin

    detail = margin.describe()

    print(f"  enabled           : {detail['enabled']}")
    print(f"  source            : {detail['source']} "
          f"(broker calc available: "
          f"{detail['broker_calculation_available']})")
    print(f"  accounts checked  : {detail['sources']}")
    print(f"  account leverage  : {detail['leverage']}")

    mid = quote["mid"] if quote else 0.0

    for lots in (0.01, 0.2):
        verdict = margin.check("XAUUSD", "XAUUSDz", lots, mid, "BUY")

        print()
        print(f"  {lots} lots @ {mid}:")
        print(f"    ok          : {verdict['ok']}")
        print(f"    source      : {verdict['source']}")

        for row in verdict.get("checked", []):
            print(f"      {row['account']:<6} required={row['required']:<10} "
                  f"available={row['available']:<12} "
                  f"source={row['source']}")

        if not verdict["ok"]:
            print(f"    -> {verdict['reason']}")

    rule("6. ENTRY-BLOCK REASONS")

    from analysis import analyse_instrument
    from core import signals

    analysis = analyse_instrument("XAUUSD")

    plan = signals.build_signal_plan(analysis)

    overall = analysis.get("overall") or {}

    print(f"  provider          : {analysis.get('provider')}")
    print(f"  broker symbol     : {analysis.get('broker_symbol')}")
    print(f"  engine score      : {overall.get('score')} "
          f"(threshold {config.MIN_SIGNAL_SCORE})")
    print(f"  engine bias       : {overall.get('bias')} "
          f"/ {overall.get('agreement')}")
    print(f"  regime            : "
          f"{(analysis.get('regime') or {}).get('regime')}")

    print()
    print("  timeframes:")

    for name, report in (analysis.get("timeframes") or {}).items():
        atr = (report.get("indicators") or {}).get("atr") or {}

        print(f"    {name:<4} {str(report.get('signal')):<8} "
              f"score={report.get('score'):<6} "
              f"atr={round(atr.get('value') or 0, 3)}")

    print()
    print(f"  DECISION          : {plan['decision']}")
    print(f"  plan built        : {plan.get('plan') is not None}")

    if plan.get("reasons"):
        print()
        print("  reasons:")

        for reason in plan["reasons"]:
            print(f"    - {reason}")

    if plan.get("provenance"):
        print()
        print(f"  provenance ok     : {plan['provenance']['ok']}")

    rule("7. READINESS")

    ready = []

    if provider_name == "mt5":
        ready.append(("provider is MT5", True))
    else:
        ready.append(("provider is MT5", False))

    ready.append((
        "MT5_ENABLED is False",
        config.MT5_ENABLED is False,
    ))
    ready.append((
        "may_submit_live_order is False",
        __import__("providers.platform_gate", fromlist=["x"])
        .may_submit_live_order()[0] is False,
    ))
    ready.append((
        "autopilot is off",
        __import__("paper.autopilot", fromlist=["x"])
        .get_autopilot().may_open()[0] is False,
    ))
    ready.append((
        "margin gate on",
        config.MARGIN_GATE_ENABLED is True,
    ))
    ready.append((
        "local AI off",
        config.LOCAL_AI_ENABLED is False,
    ))
    ready.append((
        f"broker schedule and gate agree on session state",
        agree,
    ))

    for label, passed in ready:
        print(f"  [{'ok' if passed else '!!'}] {label}")

    print()
    print("  READ-ONLY OBSERVATION. No order was placed. Nothing was changed.")


# ============================================================
# WATCH
# ============================================================

def watch(seconds):
    """
    Sample the feed and report when ticks resume.

    The only way to tell a closed market from a dead feed is to wait
    and see which one it turns out to be.
    """
    rule(f"WATCHING {seconds}s - has the feed come alive?")

    provider = resolver.get_provider_for_live("XAUUSD")

    seen = set()
    first_tick = None
    last_tick = None
    started = time.time()

    while time.time() - started < seconds:
        quote = resolver.quote("XAUUSD") if provider else None

        tick = quote.get("time") if quote else None

        if tick:
            seen.add(tick)

            if first_tick is None:
                first_tick = tick

            last_tick = tick

        elapsed = int(time.time() - started)

        print(f"    t+{elapsed:>4}s  tick={stamp(tick)}  "
              f"distinct_ticks={len(seen)}")

        time.sleep(15)

    print()
    print(f"  distinct tick timestamps seen : {len(seen)}")

    if len(seen) > 1:
        print("  THE FEED IS LIVE - ticks are advancing.")

    elif len(seen) == 1:
        print(f"  Feed connected but frozen at {stamp(first_tick)}.")
        print("  That is a shut market OR a dead feed; the clock decides.")

    else:
        print("  No ticks at all. The feed is not answering.")

    return len(seen)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", type=int, default=0,
                        help="also sample the feed for N seconds")

    args = parser.parse_args()

    print()
    print("=" * 74)
    print("  READ-ONLY SESSION OBSERVATION - XAUUSD / Exness demo")
    print("=" * 74)
    print()
    print(f"  started {now_utc().strftime('%Y-%m-%d %H:%M:%S')} UTC")

    observe()

    if args.watch:
        watch(args.watch)


if __name__ == "__main__":
    main()