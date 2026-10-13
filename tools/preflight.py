"""
GOLD-ONLY PREFLIGHT
===================

Answers one question before anything is armed: if a gold trade were
taken right now, on real Exness data, would every number in it be
right?

This places no order. It runs the same fetch, the same analysis,
the same scoring, the same risk calculation and the same fill model
the scanner would run, and prints what each stage produced, with the
broker's own figures beside ours where the two can disagree.

What it checks
--------------

    live quote      bid, ask, mid, spread, in points and in pips
    precision       digits, point, tick size, tick value,
                    contract size, and the volume limits - ours
                    against the broker's, with disagreements named
    pip arithmetic  that a pip is a whole number of ticks, and what
                    that makes a pip worth
    data freshness  how old the quote is, and how old the newest
                    closed bar is
    session         whether the metals session will accept an entry
    spread gate     whether the live spread is trustworthy and
                    inside the ceiling
    signal          score, direction, and every gate the signal
                    chain applies, with the reasons
    risk            stop, target, reward:risk, dollar risk, lot
                    size, and the cap if one applied
    margin          whether that lot size is actually margined
    every blocker   if the trade cannot happen, the specific reason

Precision is the reason this exists
-----------------------------------

risk.sizing.symbol_economics had three independent faults stacked,
each hidden by an except clause, which together meant the live
broker figures were never once used:

    get_client()      imported core.connection, which does not exist
    is_connected()    a method MT5Provider does not have
    symbol_info()     was passed the canonical name, which the
                      terminal does not recognise

On gold that produced point 0.01 against the broker's 0.001 and
tick_value 1.0 against the broker's 0.1 - ten times out in
opposite directions, and near enough to cancel in pip_value that
nothing downstream looked wrong.

So the preflight compares our numbers to the broker's, field by
field, and fails if they disagree. A preflight that only printed our
own figures would have reported a confident plan built on a guess.

Run: python tools/preflight.py
"""

import io
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import analyse_instrument
from core import session as session_filters
from core import signals as signal_engine
from data import fetcher
from providers import resolver
from risk import caps
from risk import sizing
from storage.db import get_db

CANONICAL = "XAUUSD"

RESULTS = {}
CHECKS = []


def say(*parts):
    print(*parts, flush=True)


def verdict(key, passed, detail=""):
    RESULTS[key] = bool(passed)

    CHECKS.append((key, bool(passed), detail))

    say("  [%s] %-26s %s" % ("PASS" if passed else "FAIL", key, detail))


def rule(title):
    say()
    say("=" * 88)
    say(title)
    say("=" * 88)


# ============================================================
# 1. QUOTE
# ============================================================

def check_quote(canonical):
    rule(f"1. LIVE QUOTE  ({canonical})")

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    received = time.time()
    quote = provider.quote(canonical)

    if not quote:
        verdict("QUOTE AVAILABLE", False, "no quote returned")
        return None

    # Independent read, so the comparison is not one function asked
    # twice.
    direct = provider._binding().symbol_info_tick(symbol)

    bid = quote["bid"]
    ask = quote["ask"]

    say()
    say("  broker symbol          %s" % symbol)
    say("  bid                    %s" % bid)
    say("  ask                    %s" % ask)
    say("  mid                    %s" % quote.get("mid"))
    say("  spread, points         %s" % quote.get("spread_points"))
    say("  spread source          %s" % quote.get("spread_source"))
    say("  spread trustworthy     %s" % quote.get("spread_trustworthy"))
    say("  broker tick time_msc   %s" % quote.get("time_msc"))
    say("  received at            %s"
        % datetime.fromtimestamp(received, timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + " UTC")

    msc = quote.get("time_msc") or 0

    if msc:
        age = (received - msc / 1000.0) * 1000.0

        say("  DATA AGE               %.1f ms" % age)

        verdict("QUOTE FRESH", age < 30000, f"age {age:.0f} ms")

    say()
    say("  independent terminal read:")
    say("    direct bid            %s" % (direct.bid if direct else "-"))
    say("    direct ask            %s" % (direct.ask if direct else "-"))

    same = (
        direct is not None
        and abs(float(bid) - float(direct.bid)) < 1e-9
        and abs(float(ask) - float(direct.ask)) < 1e-9
    )

    verdict(
        "PRICE MATCHES TERMINAL", same,
        "provider price equals a direct read" if same
        else "provider price differs from the terminal",
    )

    if quote.get("spread_fault"):
        say()
        say("  SPREAD FAULT           %s" % quote["spread_fault"])

    verdict("QUOTE AVAILABLE", True, f"{bid} / {ask}")

    return quote


# ============================================================
# 2. PRECISION
# ============================================================

def check_precision(canonical):
    rule(f"2. BROKER PRECISION  ({canonical})")

    economics = sizing.symbol_economics(canonical)

    if not economics:
        verdict("ECONOMICS AVAILABLE", False, "unknown instrument")
        return None

    provider = resolver.get_provider_for(canonical)
    symbol = provider.broker_symbol(canonical)

    info = provider._binding().symbol_info(symbol)

    if info is None:
        verdict("BROKER SPEC READABLE", False, "symbol_info returned None")
        return economics

    say()
    say("  %-22s %-14s %-14s %s"
        % ("field", "ours", "broker", ""))
    say("  " + "-" * 66)

    pairs = (
        ("digits", "digits"),
        ("point", "point"),
        ("tick_size", "trade_tick_size"),
        ("tick_value", "trade_tick_value"),
        ("contract_size", "trade_contract_size"),
        ("volume_min", "volume_min"),
        ("volume_max", "volume_max"),
        ("volume_step", "volume_step"),
    )

    disagreements = []

    for ours_key, broker_key in pairs:
        ours = economics.get(ours_key)
        theirs = getattr(info, broker_key)

        agrees = (
            ours is not None
            and theirs is not None
            and abs(float(ours) - float(theirs)) < 1e-12
        )

        if not agrees:
            disagreements.append(
                f"{ours_key}: ours {ours} vs broker {theirs}"
            )

        say("  %-22s %-14s %-14s %s"
            % (ours_key, ours, theirs, "" if agrees else "*** DIFFERS"))

    say()
    say("  source                  %s" % economics["source"])
    say("  pip_size                %s" % economics["pip_size"])
    say("  ticks per pip           %s" % economics["ticks_per_pip"])
    say("  pip_value               %s per pip per lot"
        % economics["pip_value"])

    verdict(
        "PRECISION MATCHES BROKER", not disagreements,
        "every field agrees" if not disagreements
        else "; ".join(disagreements)[:90],
    )

    verdict(
        "ECONOMICS FROM PLATFORM",
        economics["source"] == "MetaTrader 5 terminal",
        f"source is {economics['source']!r}",
    )

    verdict(
        "PIP IS WHOLE TICKS",
        economics["pip_ticks_integral"],
        f"{economics['ticks_per_pip']} ticks per pip",
    )

    # The specific fault this whole exercise exists to catch.
    verdict(
        "GOLD IS 3 DIGITS", economics["digits"] == 3,
        f"digits={economics['digits']}",
    )

    verdict(
        "GOLD POINT IS 0.001",
        abs(float(economics["point"]) - 0.001) < 1e-12,
        f"point={economics['point']}",
    )

    verdict(
        "GOLD TICK VALUE IS 0.1",
        abs(float(economics["tick_value"]) - 0.1) < 1e-12,
        f"tick_value={economics['tick_value']}",
    )

    return economics


# ============================================================
# 3. DATA
# ============================================================

def check_data(canonical):
    rule(f"3. CANDLES AND FRESHNESS  ({canonical})")

    provider = resolver.get_provider_for(canonical)

    raw = provider.candles(canonical, "M15", 300)
    handled = fetcher.candles(canonical, "M15", 300)

    if not raw or not handled:
        verdict("CANDLES AVAILABLE", False, "no candles")
        return None

    left = {c["time"]: c for c in raw}
    right = {c["time"]: c for c in handled}
    shared = set(left) & set(right)

    differences = []

    for moment in sorted(shared):
        for field in ("open", "high", "low", "close"):
            a = left[moment].get(field)
            b = right[moment].get(field)

            if a is None or b is None:
                continue

            if abs(float(a) - float(b)) > 1e-12:
                differences.append(f"{field} at {moment}")

    newest = handled[-1]

    say()
    say("  bars                   %d" % len(handled))
    say("  newest closed bar      %s UTC"
        % datetime.fromtimestamp(newest["time"], timezone.utc)
        .strftime("%Y-%m-%d %H:%M"))
    say("    open                 %s" % newest["open"])
    say("    high                 %s" % newest["high"])
    say("    low                  %s" % newest["low"])
    say("    close                %s" % newest["close"])
    say("    decimals shown       %d"
        % len(str(newest["close"]).split(".")[-1]))

    bar_age = (time.time() - newest["time"]) / 60.0

    say("    bar age              %.1f min" % bar_age)

    verdict("CANDLES UNALTERED", not differences,
            f"{len(shared)} bars identical" if not differences
            else f"{len(differences)} field difference(s)")

    # Bar age is measured against the timeframe plus a margin, not
    # against a fixed number of minutes.
    #
    # The newest bar we read is the last CLOSED one. The forming bar
    # at position 0 is excluded on purpose, so the newest bar is
    # always somewhere between zero and one full timeframe old. On
    # M15 that is up to 15 minutes, and a check written as "under 16
    # minutes" fails whenever the clock lands just after a bar
    # boundary - which is not staleness, it is the timeframe doing
    # what a timeframe does.
    #
    # What would be staleness is a gap larger than the timeframe,
    # and that is what this measures.
    timeframe_seconds = 15 * 60
    allowed = timeframe_seconds * 1.5

    verdict("NEWEST BAR RECENT", bar_age * 60 <= allowed,
            f"{bar_age:.1f} min, within one M15 bar plus margin")

    # Precision. The bar's close is a float, and float arithmetic on
    # 4123.997 can render as 4123.9970000000003 or land on a whole
    # number, so counting decimal places in the printed value tests
    # the formatter rather than the data.
    #
    # What matters is that the value sits on a real broker tick. A
    # close of 4134.05 is on a 0.001 tick, it simply has a trailing
    # zero the broker would not print either.
    economics = sizing.symbol_economics(canonical)
    tick = economics["tick_size"]

    steps = float(newest["close"]) / tick
    on_tick = abs(steps - round(steps)) < 1e-6

    say("    on a %.3f tick      %s" % (tick, "yes" if on_tick else "NO"))

    verdict(
        "BAR PRECISION IS BROKER TICK", on_tick,
        f"close {newest['close']} on a {tick} tick",
    )

    # Separately: the config digits must match the broker, so that
    # stops and targets are rounded to a price the market trades at.
    verdict(
        "CONFIG DIGITS MATCH BROKER",
        int(config.INSTRUMENTS[canonical].get("digits") or 0)
        == int(economics["digits"]),
        f"config {config.INSTRUMENTS[canonical].get('digits')} "
        f"vs broker {economics['digits']}",
    )

    return handled


# ============================================================
# 4. SESSION AND SPREAD
# ============================================================

def check_session_and_spread(canonical, quote):
    rule(f"4. SESSION AND SPREAD  ({canonical})")

    open_ok, open_reason = session_filters.is_market_open(canonical)
    remaining = session_filters.minutes_to_close(canonical)

    filters = session_filters.run_all_filters(
        canonical,
        quote.get("spread_points"),
        spread_trustworthy=quote.get("spread_trustworthy"),
        spread_fault=quote.get("spread_fault"),
        point=quote.get("point"),
    )

    say()
    say("  market open            %s  (%s)"
        % ("yes" if open_ok else "NO", open_reason))

    say("  minutes to close       %s"
        % (f"{int(remaining)}" if remaining is not None else "-"))

    say()
    say("  every session filter:")
    say()

    for entry in filters["checks"]:
        say("    %-24s %-5s %s"
            % (entry["name"], "ok" if entry["pass"] else "BLOCK",
               str(entry["reason"])[:74]))

    say()
    verdict("MARKET OPEN", open_ok, open_reason[:70])
    verdict("SESSION FILTERS PASS", filters["pass"],
            "all filters pass" if filters["pass"]
            else "blocked by " + ", ".join(filters["blocked_by"]))

    verdict("SPREAD TRUSTWORTHY",
            quote.get("spread_trustworthy") is True,
            "live spread is measurable" if quote.get("spread_trustworthy")
            else str(quote.get("spread_fault"))[:70])

    return filters


# ============================================================
# 5. SIGNAL
# ============================================================

def check_signal(canonical, resolution):
    rule(f"5. SIGNAL  ({canonical})")

    analysis = analyse_instrument(canonical, resolution)

    if analysis.get("error"):
        verdict("ANALYSIS COMPLETED", False, analysis["error"])
        return None, None

    overall = analysis.get("overall") or {}

    say()
    say("  bias                   %s" % overall.get("bias"))
    say("  score                  %s" % overall.get("score"))
    say("  agreement              %s" % overall.get("agreement"))
    say("  conflicting            %s" % overall.get("conflicting"))
    say("  regime                 %s"
        % ((analysis.get("regime") or {}).get("label")
           or analysis.get("regime")))

    timeframes = analysis.get("timeframes") or {}

    if timeframes:
        say()
        say("  per timeframe:")
        say()
        say("    %-8s %-9s %-9s %-9s %s"
            % ("tf", "score", "bias", "agreement", "candles"))

        for name in sorted(timeframes):
            entry = timeframes[name] or {}
            combined = entry.get("combined") or entry.get("overall") or {}

            say("    %-8s %-9s %-9s %-9s %s"
                % (name,
                   combined.get("score"),
                   combined.get("bias"),
                   combined.get("agreement"),
                   len(entry.get("candles") or [])))

    signal = signal_engine.build_signal_plan(analysis)
    analysis["signal"] = signal

    say()
    say("  decision               %s" % signal.get("decision"))
    say("  score after gates      %s" % signal.get("score"))
    say("  direction              %s" % signal.get("direction"))
    say("  threshold              %s" % config.MIN_SIGNAL_SCORE)

    reasons = signal.get("reasons") or []

    if reasons:
        say()
        say("  reasons:")
        say()

        for reason in reasons:
            say("    - %s" % reason[:80])

    verdict("ANALYSIS COMPLETED", True,
            f"score {overall.get('score')}")

    verdict(
        "SIGNAL BUILT", bool(signal),
        f"{signal.get('decision')} at score {signal.get('score')}",
    )

    # Not a failure that there is no signal. Recording it as one
    # would train the reader to ignore FAIL lines.
    verdict("SCORE IS REPORTABLE",
            signal.get("score") is not None,
            f"score {signal.get('score')} vs threshold "
            f"{config.MIN_SIGNAL_SCORE}")

    return analysis, signal


# ============================================================
# 6. RISK
# ============================================================

def check_risk(canonical, analysis, signal, economics):
    rule(f"6. RISK AND SIZING  ({canonical})")

    plan = signal.get("plan") or {}

    if not plan:
        say()
        say("  No plan, because there is no signal.")
        say("  A risk figure here would be a number invented for the")
        say("  sake of printing one.")
        say()

        # Not a failure. The system did exactly what it should: found
        # no qualifying setup and refused to build a trade around
        # that. Recording it as FAIL would put a red line in the
        # preflight for correct behaviour, and train the reader to
        # ignore red lines.
        say("  The sizing chain is still exercised below, against a")
        say("  plan built from live prices, so that the arithmetic is")
        say("  verified even when the market is offering nothing.")
        say()

        verdict("NO TRADE WITHOUT A SIGNAL", True,
                "correctly refused to build a plan")

        return check_sizing_arithmetic(canonical, economics)

    say()
    say("  entry                  %s" % plan.get("entry"))
    say("  stop loss              %s" % plan.get("stop_loss"))
    say("  take profit            %s" % plan.get("take_profit"))
    say("  stop distance, pips    %s" % plan.get("stop_pips"))
    say("  reward:risk            %s" % plan.get("risk_reward"))
    say("  lots                   %s" % plan.get("lots"))
    say("  direction              %s" % plan.get("direction"))

    digits = economics["digits"]
    tick = economics["tick_size"]

    say()
    say("  precision check on every price the plan names:")
    say()

    off_tick = []

    for label in ("entry", "stop_loss", "take_profit"):
        value = plan.get(label)

        if value is None:
            continue

        steps = float(value) / tick
        integral = abs(steps - round(steps)) < 1e-6

        decimals = len(str(float(value)).split(".")[-1])

        say("    %-20s %-12s decimals %d  on a %.3f tick: %s"
            % (label, value, decimals, tick,
               "yes" if integral else "NO"))

        if not integral:
            off_tick.append(label)

        if decimals > digits:
            off_tick.append(f"{label} exceeds broker digits")

    verdict("PRICES ON BROKER TICKS", not off_tick,
            "every level is a tradable price" if not off_tick
            else ", ".join(off_tick))

    say()
    say("  sizing:")
    say()

    sizing_info = plan.get("sizing") or {}

    for key in (
        "equity", "risk_percent", "risk_amount", "actual_risk",
        "pip_value", "raw_lots", "capped", "cap_reason",
    ):
        if key in sizing_info:
            say("    %-22s %s" % (key, sizing_info[key]))

    lots = plan.get("lots") or 0

    say("    %-22s %s" % ("final lots", lots))

    cap = caps.cap_for(canonical)

    say("    %-22s %s" % ("gold lot cap", cap))

    verdict("LOT WITHIN CAP", lots <= (cap or 1e9) + 1e-9,
            f"{lots} vs cap {cap}")

    verdict(
        "LOT WITHIN BROKER LIMITS",
        lots >= economics["volume_min"] - 1e-9
        and lots <= economics["volume_max"] + 1e-9,
        f"{lots} within "
        f"[{economics['volume_min']}, {economics['volume_max']}]",
    )

    step = economics["volume_step"]

    on_step = abs(
        lots / step - round(lots / step)
    ) < 1e-6 if step else True

    verdict("LOT ON BROKER STEP", on_step,
            f"{lots} on a {step} step")

    risk = sizing_info.get("actual_risk")

    equity = sizing_info.get("equity")

    if risk is not None and equity:
        percent = float(risk) / float(equity) * 100.0

        say("    %-22s %.3f%% of equity" % ("actual risk %", percent))

        verdict("RISK WITHIN LIMIT",
                percent <= config.RISK_PER_TRADE_PERCENT + 1e-9,
                f"{percent:.3f}% vs "
                f"{config.RISK_PER_TRADE_PERCENT}% limit")

    # Margin. A lot size that cannot be held is a plan that fails at
    # the broker, after the analysis said yes.
    margin = sizing.margin_check(
        canonical, lots, plan.get("entry"), economics
    )

    say()
    say("    %-22s %s" % ("margin required", margin.get("required")))
    say("    %-22s %s" % ("margin available", margin.get("available")))
    say("    %-22s %s" % ("notional", margin.get("notional")))
    say("    %-22s %s" % ("ok", margin.get("ok")))

    verdict("MARGIN AVAILABLE", margin.get("ok") is True,
            f"required {margin.get('required')} vs "
            f"available {margin.get('available')}")

    # The adaptive floor. A fixed $0.40 target against a $50 risk is
    # a 1:125 ratio, which no strategy survives; the floor must stay
    # a floor.
    target = plan.get("take_profit")

    if target and plan.get("stop_loss") and lots:
        distance = abs(float(target) - float(plan.get("entry")))

        per_lot = distance / economics["pip_size"] * economics["pip_value"]
        expected = per_lot * float(lots)

        say()
        say("    %-22s %.4f price = %.2f pips = $%.2f at %.2f lots"
            % ("target value", distance, distance / economics["pip_size"],
               expected, lots))

        if config.PROFIT_TAKE_MIN_FLOOR:
            verdict(
                "TARGET CLEARS FLOOR",
                expected >= float(config.PROFIT_TAKE_MIN_FLOOR),
                f"${expected:.2f} vs floor "
                f"${config.PROFIT_TAKE_MIN_FLOOR}",
            )

    return plan


# ============================================================
# 6b. SIZING ARITHMETIC, VERIFIED INDEPENDENTLY
# ============================================================

def check_sizing_arithmetic(canonical, economics):
    """
    Prove the lot chain against hand arithmetic, with no signal needed.

    A preflight that only inspects a plan verifies nothing on any
    run where the market is quiet - which, on a system built to
    refuse most trades, is most runs. So the chain is exercised
    directly: price distance to ticks, ticks to money, money to lots,
    then back out again, and the two answers are compared.

    The point is to catch an off-by-a-power-of-ten in the middle of
    the risk engine. That is the failure this whole exercise exists
    to rule out, and it will not announce itself through a plan.
    """
    rule(f"6b. SIZING ARITHMETIC  ({canonical})")

    provider = resolver.get_provider_for(canonical)
    quote = provider.quote(canonical)

    entry = quote.get("ask")
    pip_size = economics["pip_size"]
    tick_size = economics["tick_size"]
    tick_value = economics["tick_value"]

    say()
    say("  live ask               %s" % entry)
    say("  pip_size               %s" % pip_size)
    say("  tick_size              %s" % tick_size)
    say("  tick_value             %s per tick per lot" % tick_value)
    say("  ticks per pip          %s"
        % (pip_size / tick_size if tick_size else "-"))

    failures = 0

    for stop_pips in (2.0, 4.0, 8.0, 20.0):
        distance = stop_pips * pip_size
        ticks = distance / tick_size
        cost_per_lot = ticks * tick_value

        engine = sizing.calculate_lots(distance, economics, 50.0)

        # The same answer, derived here without the engine.
        by_hand = 50.0 / cost_per_lot if cost_per_lot else 0.0

        raw = float(engine.get("raw_lots") or 0)

        agrees = abs(raw - by_hand) <= max(0.01, by_hand * 0.01)

        if not agrees:
            failures += 1

        say()
        say("  %5.1f pip stop: %.3f price = %.0f ticks = $%.2f per lot"
            % (stop_pips, distance, ticks, cost_per_lot))
        say("            engine raw %-9s by hand %-9s %s"
            % (round(raw, 4), round(by_hand, 4),
               "agree" if agrees else "*** DISAGREE"))

        final = caps.apply(canonical, raw)["lots"]

        say("            after gold cap %-7s final %-7s risk $%.2f"
            % (caps.cap_for(canonical), final,
               final * cost_per_lot))

        verdict(
            f"LOT MATH {stop_pips:g} PIPS", agrees,
            f"engine {round(raw, 4)} vs hand {round(by_hand, 4)}",
        )

        verdict(
            f"CAP APPLIED AT {stop_pips:g} PIPS",
            final <= (caps.cap_for(canonical) or 1e9) + 1e-9,
            f"{final} <= cap {caps.cap_for(canonical)}",
        )

    # A stop that is a whole number of ticks, and a target that is
    # too, is the difference between a price the market trades at and
    # one it does not.
    say()
    say("  stop and target rounding, from the live ask:")
    say()

    atr = float(entry) * 0.001

    for direction in ("BUY", "SELL"):
        # suggested_stop returns a dict, not a price. Reading it as a
        # number silently produced a TypeError three calls later,
        # inside suggested_target, where the traceback pointed at the
        # arithmetic rather than at the call that got the shape
        # wrong.
        stop = sizing.suggested_stop(
            direction, entry, atr=atr, pip_size=pip_size, min_pips=10
        )

        stop_price = (
            stop.get("price") if isinstance(stop, dict) else stop
        )

        target = sizing.suggested_target(
            direction, entry, stop_price, pip_size=pip_size,
            reward_risk=1.5,
        )

        target_price = (
            target.get("price") if isinstance(target, dict) else target
        )

        say()
        say("  %s, as the helpers return it:" % direction)
        say("    stop                 %s   <- unrounded" % stop_price)
        say("    target               %s   <- unrounded"
            % target_price)

        # The helpers return raw arithmetic. Rounding to a tradable
        # tick happens in build_trade_plan, and a check that called
        # the helpers directly was reporting five-decimal prices as
        # untradable - which is true of the helper's output and
        # irrelevant to what an order would carry.
        #
        # So this rounds the way the engine does, using the broker's
        # own tick rather than a power of ten, and checks that. If the
        # engine's rounding and the broker's tick ever disagree, that
        # is what this catches.
        # The stop is rounded to the instrument's decimals, the target
        # away from the entry. Both are what build_trade_plan does.
        digits = int(economics["digits"])

        rounded_stop = round(float(stop_price), digits)

        rounded_target = sizing._round_away(
            entry, target_price, direction, digits
        )

        say("    after engine rounding to %d dp:" % digits)
        say("    stop                 %s" % rounded_stop)
        say("    target               %s" % rounded_target)

        for label, value in (
            ("stop", rounded_stop), ("target", rounded_target)
        ):
            if value is None:
                say("    %-6s %-6s none returned" % (direction, label))
                continue

            steps = float(value) / tick_size
            on_tick = abs(steps - round(steps)) < 1e-6

            say("    %-6s %-6s %-12s %8.0f ticks  %s"
                % (direction, label, value, steps,
                   "tradable" if on_tick else "NOT A TICK"))

            verdict(
                f"{direction} {label.upper()} IS A TICK", on_tick,
                f"{value} on a {tick_size} tick",
            )

        if rounded_stop and rounded_target:
            risk = abs(float(entry) - float(rounded_stop))
            reward = abs(float(rounded_target) - float(entry))

            if risk > 0:
                ratio = reward / risk

                say("    %-6s reward:risk   %.4f" % (direction, ratio))

                verdict(
                    f"{direction} REWARD:RISK >= 1.5",
                    ratio >= 1.4999,
                    f"{ratio:.4f}",
                )

    return None


# ============================================================
# MAIN
# ============================================================

def main():
    say("=" * 88)
    say("GOLD-ONLY PREFLIGHT")
    say("=" * 88)
    say()
    say("  Places no order. Nothing here opens a position.")
    say()
    say("  MT5_ENABLED            %s" % config.MT5_ENABLED)
    say("  MIN_SIGNAL_SCORE       %s" % config.MIN_SIGNAL_SCORE)
    say("  trading universe       %s"
        % ", ".join(config.trading_universe()))
    say("  validated universe     %d instruments, held back"
        % len(config.VALIDATED_UNIVERSE))

    resolver.resolve()
    resolution = resolver.get_resolution()

    quote = check_quote(CANONICAL)

    if not quote:
        say()
        say("  No quote. Preflight cannot continue.")
        return 1

    economics = check_precision(CANONICAL)
    check_data(CANONICAL)
    check_session_and_spread(CANONICAL, quote)

    analysis, signal = check_signal(CANONICAL, resolution)

    if analysis and signal and economics:
        check_risk(CANONICAL, analysis, signal, economics)

    # ---- verdict ------------------------------------------------
    rule("PREFLIGHT VERDICT")

    say()

    for key, passed, detail in CHECKS:
        say("  %-28s %-5s %s" % (key, "PASS" if passed else "FAIL",
                                 detail[:44]))

    failures = [k for k, v in RESULTS.items() if not v]

    say()
    say("  %d checks, %d failed" % (len(RESULTS), len(failures)))

    if failures:
        say()
        say("  FAILED: %s" % ", ".join(failures))

    say()
    if failures:
        say("  PREFLIGHT FAILED. Do not arm anything.")
    else:
        say("  Every check passed. Precision matches the broker, the")
        say("  quote is fresh and matches a direct terminal read, and")
        say("  every price the plan names is a tradable tick.")
        say()
        if signal and signal.get("decision") != "SIGNAL":
            say("  There is currently no signal, which is a statement")
            say("  about the market and not about the system. The bot")
            say("  will wait, and that is the intended behaviour.")

    say()
    say("  NO ORDER WAS PLACED. MT5_ENABLED = %s." % config.MT5_ENABLED)
    say("=" * 88)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
