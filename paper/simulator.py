"""
Paper - Fill Simulator
======================

Turns a candle into fill decisions, for backtesting.

The simulator walks forward through history one candle at a time. On
each bar it asks three questions in a fixed order:

    1. Did an open position hit its stop or target?
    2. Did a new signal appear, and was the order filled?
    3. What is the position worth now?

Order matters. Exits are resolved before entries, because a position
that stopped out on this bar cannot also open a new one on it.

Pessimistic intrabar ordering
-----------------------------
A single candle gives no information about the order of its high and
its low. When both a stop and a target fall inside one bar, the stop
is assumed to have come first. That understates results, which is the
only safe direction to be wrong in: an optimistic simulator will
happily show you a 70% win rate on a strategy that loses money live.
"""

import datetime
import os

import config
from analysis import analyse_timeframe, combine_timeframes
from patterns import detect, confluence
from indicators import snapshot as indicator_snapshot


# The close reason used for positions still open when the data ends.
#
# Named as a constant because it is now load-bearing: the statistics
# filter on it, so a typo here would quietly put censored trades back
# into the profit figures without any error.
END_OF_DATA = "END OF DATA"


# ============================================================
# SPREAD MODEL
# ============================================================
#
# Historical candle data carries no spread field. Measured over
# 7,225 replayed bars, 3,403 of them - 47% - supplied spread = 0,
# and the rest clustered tightly: 40 points on 1,227 bars, 50 on 790,
# 57 on 609, 60 on 589, with a maximum of 303.
#
# core.session.check_spread refuses a spread it cannot measure:
#
#   if not spread_points or spread_points <= 0:
#       return False, "Spread is zero or absent ..."
#
# That is correct behaviour and it was not changed. The consequence,
# though, was that 2,844 of the replay's 7,225 decisions - 39% - were
# refused because the DATA could not price a round trip, not because
# the setup was bad. Those bars were never decidable. The trade count
# collapse from 191 to 7 is mostly this.
#
# So the missing datum is supplied rather than the gate relaxed. A
# bar with no spread is given one drawn from the distribution of bars
# that do have one - the real observed distribution from the same
# instrument and the same feed, not an invented average - and is
# labelled MODELLED everywhere it appears. A backtest result built
# partly on modelled spreads says so, rather than quietly reporting
# them as observed.
#
# The live gate is untouched. Nothing here runs outside a backtest.

def state_audit_paths(data_dir=None):
    """
    Where the paper records live, for the state audit.

    Read-only. The audit refuses to answer if these cannot be read,
    which is the point: an unreadable record is not an absent record.

    THIS USED TO POINT AT THE WRONG BOT'S LOG
    -----------------------------------------
    `session_trades` was `logs/paper_session_trades.jsonl`, written by the
    EXTERNAL paper session - a separate process that last wrote on
    2026-10-12. The in-process engine never wrote to it. So the first
    position the engine opened was, from the audit's point of view, a
    position in the live account that no record explained, and
    STATE_CONSISTENCY blocked every subsequent entry.

    The account was right; the record was about a different account. It now
    points at `paper/trade_log.py`, the log the engine itself writes.

    `session_snapshot` is None on purpose. It exists to cross-check the
    account against a SECOND book - the external session's own snapshot.
    The internal engine has no second book: `paper_account.json` is both
    the account and the snapshot, and comparing it with itself would
    report every position as a duplicate. One book, checked against the
    log of how it got that way, is the honest comparison.
    """
    from paper import trade_log

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = data_dir or os.path.join(root, "data")

    return {
        "session_trades": trade_log.path(data_dir=data_dir),
        "session_snapshot": None,
        "account": os.path.join(data_dir, "paper_account.json"),
    }


OBSERVED = "OBSERVED"
MODELLED = "MODELLED"
CONFIG_FALLBACK = "CONFIG_FALLBACK"


def spread_profile(candles):
    """
    The spread values this replay actually observed, in points.

    Returns (values, source). `source` is CONFIG_FALLBACK when no bar
    carried a spread at all, in which case the profile is a single
    value derived from config so the replay is still decidable and
    still visibly not measured.
    """
    values = []
    for candle in candles or []:
        raw = candle.get("spread")
        try:
            raw = float(raw)
        except (TypeError, ValueError):
            continue
        if raw and raw > 0:
            values.append(raw)

    if values:
        return values, OBSERVED

    spec = config.INSTRUMENTS.get(getattr(candles, "canonical", "") or "", {})
    pip = float(spec.get("pip") or 0.1)
    point = float(spec.get("point") or 0.001) or 0.001
    pips = float(spec.get("spread_pips") or 1.0)
    return [round((pips * pip) / point, 2)], CONFIG_FALLBACK


def spread_for_bar(bar, profile, source):
    """
    (spread_points, source) for one bar.

    Deterministic on purpose. The choice is indexed off the bar's own
    timestamp rather than drawn at random, so a replay is
    reproducible: the same bar always gets the same spread, and two
    runs of the same backtest are comparable line for line. A random
    draw would make every rerun a different experiment and there
    would be no fixed point to measure improvements against.
    """
    raw = bar.get("spread")
    try:
        raw = float(raw)
    except (TypeError, ValueError):
        raw = None

    if raw and raw > 0:
        return raw, OBSERVED

    if not profile:
        return 0.0, CONFIG_FALLBACK

    index = int(bar.get("time") or 0) % len(profile)
    return profile[index], MODELLED if source == OBSERVED else source


def _quote_for(canonical, close, spread_points):
    """
    A quote that costs the spread it claims.

    This used to be bid = ask = close, i.e. a book that never
    crosses. The spread gate was then shown a spread it had been
    told about while the fills were charged none at all, so every
    backtest trade was free to enter and free to leave.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}
    point = float(spec.get("point") or 0.001) or 0.001
    digits = int(spec.get("digits") or 3)

    half = (float(spread_points or 0.0) * point) / 2.0

    return {
        "mid": close,
        "bid": round(close - half, digits),
        "ask": round(close + half, digits),
        "spread_points": spread_points,
        "spread_trustworthy": True,
        "spread_fault": None,
        "point": point,
        "digits": digits,
    }


def entry_check_for(canonical):
    """Where core.decision looks up entry_location.check."""
    from core import decision as decision_module

    return decision_module.entry_location.check


def daily_cap_hit(realised_today, capital):
    """
    Has the day's realised loss reached MAX_DAILY_LOSS_PERCENT?

    Delegates to the PRODUCTION decision so the two cannot drift. This
    used to be a second implementation, and the two disagreed in two
    ways that mattered:

      * an unknown balance returned "no cap" here, which fails OPEN,
        while the governor blocks. A backtest could therefore trade
        through a daily loss limit that the live account would have
        refused - the backtest reporting safety the account did not
        have.
      * the ceiling was computed from the RUN's opening balance and
        held for the whole replay, so an account that fell from 10,000
        to 9,000 kept a 300 ceiling where production would have used
        270. The backtest was the more permissive of the two.

    Now both call risk.governor.daily_loss_verdict, which fails closed
    and takes the day's opening balance.
    """
    from risk.governor import daily_loss_verdict

    allowed, _ = daily_loss_verdict(realised_today, capital)
    return not allowed


def realised_total(closed):
    """
    Cumulative realised cash across every closed position.

    `closed` holds DICTS. An earlier version read them with getattr,
    which returns 0.0 for every field on a dict, so the daily total
    stayed at zero and the cap never fired - a safety control that was
    present, reported as present, and did nothing.
    """
    total = 0.0
    for record in closed or []:
        value = (record.get("profit") if isinstance(record, dict)
                 else getattr(record, "profit", 0.0))
        total += float(value or 0.0)
    return total


def _relax_at_resistance_only(original):
    """
    Neutralise an AT_RESISTANCE refusal, and nothing else.

    Returns a replacement for entry_location.check. A refusal is
    neutralised only when EVERY blocker on it is AT_RESISTANCE, so a
    bar that is simultaneously at resistance and at support, or
    flagged INTO_TREND, is still refused. INTO_TREND arrives as its own
    flag rather than as a blocker and is copied through untouched.
    """
    def wrapper(analysis, direction, mid=None, atr=None, *a, **kw):
        result = original(analysis, direction, mid=mid, atr=atr, *a, **kw)

        if result.get("ok"):
            return result

        blockers = result.get("blockers") or []
        codes = {b.get("code") for b in blockers}

        if codes != {"AT_RESISTANCE"}:
            return result

        relaxed = dict(result)
        relaxed["ok"] = True
        relaxed["blockers"] = []
        relaxed["reason"] = (
            "AT_RESISTANCE neutralised for the counterfactual only."
        )
        relaxed["counterfactual_relaxed"] = "AT_RESISTANCE"
        return relaxed

    return wrapper


# ============================================================
# SIGNAL GENERATION
# ============================================================

def build_signal(candles, canonical, score_threshold=None):
    """
    Decide whether to open on this candle.

    Only the setup timeframe is evaluated here. Multi-timeframe
    confluence needs history that does not exist yet at the start of
    a backtest, so the first bars are traded on single-timeframe
    evidence and the MTF check is applied once enough history
    accumulates. Being explicit about that matters, because the
    early trades are genuinely lower quality.
    """
    if score_threshold is None:
        score_threshold = config.MIN_SIGNAL_SCORE

    if not candles or len(candles) < 50:
        return None

    snapshot = indicator_snapshot(candles)
    patterns = detect(candles, lookback=1)
    cross = confluence(patterns, snapshot)

    if cross["adjusted_bias"] not in ("BULLISH", "BEARISH"):
        return None

    # None disables the gate, matching parity.decide(). Comparing
    # against None would raise TypeError, so the disabled case is
    # tested first.
    if score_threshold is not None and cross["score"] < score_threshold:
        return None

    # A bullish RSI into a long is a warning, not a veto, but a
    # deeply overbought reading plus a strong pattern still gets
    # taken. The score already reflects that discount.
    return {
        "direction": "BUY" if cross["adjusted_bias"] == "BULLISH" else "SELL",
        "score": cross["score"],
        "bias": cross["adjusted_bias"],
        "patterns": [p["name"] for p in patterns["patterns"][:6]],
        "support": patterns["support"],
        "resistance": patterns["resistance"],
        "atr": (snapshot.get("atr") or {}).get("value"),
        "rsi": (snapshot.get("rsi") or {}).get("value"),
    }


# ============================================================
# SIMULATION
# ============================================================

def simulate(canonical, candles, broker, risk_percent=None,
             score_threshold=None, timeframes=None,
             candles_by_timeframe=None, shadow_ledger=None,
            relax_at_resistance=False, daily_loss_cap=False,
            capital=None):
    """
    Walk candles forward, trading what the engine finds.

    Returns a report. The broker is passed in and mutated, so the
    caller controls whether each run starts from a clean account or
    continues an existing one. Backtests want a clean account;
    the live scanner does not.

    `candles_by_timeframe` supplies the other timeframes the
    production scan reads. With it, entries are decided by
    paper.parity, which calls production's own combine_timeframes,
    session filters, entry-location check and risk planner - so the
    backtest and the bot make the same decisions on the same bars.

    `shadow_ledger`, when supplied, records a HYPOTHETICAL trade for
    every setup ENTRY_LOCATION refused. It is off by default and costs
    nothing when off: with None, no shadow code runs. It cannot change
    a decision, a balance or a position - see paper/shadow.py - and its
    results are reported under "shadow", never merged into the trade
    statistics.

    Without `candles_by_timeframe` the historical single-timeframe
    scorer is used, which
    is NOT production parity and says so in the result's
    "provenance" field rather than passing itself off as a faithful
    backtest.
    """
    if risk_percent is None:
        risk_percent = config.RISK_PER_TRADE_PERCENT

    if timeframes is None:
        timeframes = ["M15"]

    # The shadow ledger is opt-in, and a caller passing one always
    # wins. This branch exists so an existing runner - the walk-forward
    # report, which is out of bounds to edit - can turn shadow
    # collection on through the environment instead.
    #
    # Off unless ALGOCORTEX_SHADOW is set, so no baseline run changes
    # behaviour by accident.
    if shadow_ledger is None and os.environ.get("ALGOCORTEX_SHADOW"):
        from paper.shadow import ShadowLedger

        shadow_ledger = ShadowLedger(canonical)

    # ---- Counterfactual support ----------------------------------
    #
    # `relax_at_resistance` answers ONE question: what would have been
    # traded if a BUY near resistance had not been refused? It does it
    # by neutralising exactly that one refusal inside entry.check and
    # letting every other gate run as normal, so the counterfactual
    # goes through the identical decision chain rather than a
    # reimplementation of it.
    #
    # INTO_TREND is a SEPARATE flag on the same dict and is deliberately
    # left alone, as is AT_SUPPORT. Only a refusal whose entire blocker
    # list is AT_RESISTANCE is neutralised.
    _entry_original = None
    _decision_module = None
    if relax_at_resistance:
        from core import decision as _dm

        _decision_module = _dm
        _entry_original = _dm.entry_location.check
        _dm.entry_location.check = _relax_at_resistance_only(_entry_original)

    # `daily_loss_cap` makes the walk honour MAX_DAILY_LOSS_PERCENT,
    # which the ungoverned backtest broker does not enforce. It is
    # applied identically to baseline and variant so the comparison
    # between them stays honest; it is NOT the same as the production
    # broker, which is governed on other axes too.
    day_anchor = None
    day_realised = 0.0
    realised_running = 0.0
    closed_seen = 0
    capped_out = 0
    halted_for_day = False
    day_opening_balance = capital or float(
        getattr(broker, "balance", 0.0) or 0.0
    )

    results = {
        "canonical": canonical,
        "candles": len(candles or []),
        "trades": [],
        "skipped": 0,
        # Initialised here because the parity path increments it and
        # the single-timeframe path never did, so it was absent from
        # the payload entirely and read back as None.
        "signals_taken": 0,
        "skipped_no_signal": 0,
        "insufficient_risk": 0,
        "blocked_by_risk": 0,
        "provenance": "single_timeframe",
    }

    if not candles or len(candles) < 60:
        results["error"] = "Not enough history."

        return results

    warmup = 50

    # Built once, from the bars this replay will actually walk.
    profile, profile_source = spread_profile(candles)
    results["spread_source"] = profile_source
    results["spread_profile_bars"] = len(profile)

    for i in range(warmup, len(candles)):
        history = candles[:i + 1]
        current = candles[i]

        # Resolved here rather than inside the parity branch, because
        # the fill below is shared by both paths and a name defined
        # only in one branch of an if/else is a NameError waiting for
        # whichever caller takes the other branch.
        spread_points, spread_source = spread_for_bar(
            current, profile, profile_source
        )

        # The broker prices in pips; the bar reports points. The two
        # are not the same unit - on gold a point is 0.001 and a pip is
        # 0.10, so 40 points is 0.4 pips. Converting once, here, keeps
        # the broker's arithmetic in the unit it already expects.
        _spec = config.INSTRUMENTS.get(canonical) or {}
        _pip = float(_spec.get("pip") or 0.1) or 0.1
        _point = float(_spec.get("point") or 0.001) or 0.001
        spread_pips_for_broker = (float(spread_points or 0.0) * _point) / _pip

        # 1. Exits first. A position that closed on this bar cannot
        #    also open on it.
        #
        # Measure before updating, so a position that survives this
        # bar records the high and low it actually reached. Done the
        # other way round, a position closed by the high would never
        # see the low, and a position closed by the low would never
        # see the high - so half of every trade's excursion would go
        # unrecorded, and the trades that moved furthest would look
        # like the ones that moved least.
        for position in list(broker.open_positions()):
            if position.canonical != canonical:
                continue

            position.observe(current["high"])
            position.observe(current["low"])

        broker.update(canonical, current["high"])
        broker.update(canonical, current["low"])

        # Stop out on a gap, which is the realistic case when price
        # opens beyond the stop.
        for position in list(broker.open_positions()):
            if position.canonical != canonical:
                continue

            if position.direction == "BUY" and current["open"] <= position.stop_loss:
                broker.update(canonical, position.stop_loss)
            elif position.direction == "SELL" and current["open"] >= position.stop_loss:
                broker.update(canonical, position.stop_loss)

        # 2. Entries.
        #
        # Shadow trades are marked against the bar BEFORE any new entry
        # is considered, matching the order the real positions above
        # were marked. A hypothetical and a real trade opened on the
        # same bar therefore see the same excursion, which is the only
        # way the two sets are comparable.
        if shadow_ledger is not None:
            shadow_ledger.update(current, spread_points)

        # Realised P&L for the day, for the cap above.
        #
        # Positions carry a WALL-CLOCK closed_at, which is meaningless
        # on a historical replay, so the day's result is accumulated
        # from the difference in cumulative realised profit across this
        # bar rather than from any timestamp.
        if daily_loss_cap:
            _n = len(broker.closed)
            _total = realised_total(broker.closed)
            if _n > closed_seen:
                day_realised += _total - realised_running
                realised_running = _total
                closed_seen = _n

        if len(broker.open_positions()) >= config.MAX_OPEN_POSITIONS:
            continue

        # The daily loss cap, applied identically to baseline and
        # variant. The backtest broker is ungoverned by design, so
        # without this a counterfactual run can lose far more in a day
        # than the live account is permitted to.
        if daily_loss_cap:
            _day = current["time"] // 86400
            if _day != day_anchor:
                day_anchor = _day
                day_realised = 0.0
                # The day's opening balance, re-established on the
                # rollover.
                #
                # The ceiling used to be the RUN's opening balance held
                # for the whole replay, so a backtest measured 3% of
                # where the account started rather than 3% of where the
                # day opened. On an account that fell, the backtest
                # ceiling stayed wider than production's.
                day_opening_balance = float(
                    getattr(broker, "balance", 0.0) or 0.0
                )
                halted_for_day = False

            if halted_for_day:
                capped_out += 1
                continue

            if daily_cap_hit(day_realised, day_opening_balance):
                # Latched for the rest of the day, as the governor
                # latches it. Recomputing per bar meant a single
                # profitable trade later in the day could buy back
                # enough budget to resume, which production does not
                # allow: once the day's ceiling is gone, it stays gone
                # until the day rolls over.
                halted_for_day = True
                capped_out += 1
                continue

        already_in = any(
            p.canonical == canonical for p in broker.open_positions()
        )

        if already_in:
            continue

        signal = None

        # Production parity, when the caller supplied the other
        # timeframes.
        #
        # This used to loop the timeframes and call build_signal() -
        # which scores a SINGLE timeframe with patterns.confluence and
        # never applies the session filters, the entry-location gate,
        # the regime haircut or the multi-timeframe combine. Measured
        # over 1,289 real M15 bars, the old path cleared
        # MIN_SIGNAL_SCORE 95% of the time where production clears it
        # 62%, so a backtest was trading a materially more permissive
        # strategy than the bot runs.
        #
        # paper.parity exists to do this properly and calls
        # production's own functions rather than reimplementing them,
        # so this delegates instead of copying.
        if candles_by_timeframe:
            from paper import parity as parity_module

            bar = candles[i]

            # ONE quote, used for both the analysis and the decision.
            #
            # These were two separate dicts, and the second omitted
            # spread_points and spread_trustworthy. core.session
            # .check_spread refuses a spread it cannot measure, so the
            # decision saw no spread on every bar and refused every
            # one with "Blocked by Spread" - while the analysis, built
            # moments earlier from the complete quote, had the spread
            # in hand.
            #
            # The parity path therefore never produced a signal:
            # 0 trades and 0 of every counter, over a window where 344
            # bars genuinely qualify. Sharing one dict removes the
            # possibility of them disagreeing again.
            #
            # The spread is now MODELLED where the historical data has
            # none - see SPREAD MODEL above. bid and ask straddle the
            # close by half the spread, because a book quoted bid =
            # ask = close is a book that never crosses, and charging
            # nothing to enter is how a backtest ends up flattering.
            parity_quote = _quote_for(canonical, current["close"], spread_points)
            parity_quote["spread_source"] = spread_source

            if spread_source == MODELLED:
                bucket = results.setdefault(
                    "spread_model",
                    {"bars": 0, "points_total": 0.0},
                )
                bucket["bars"] += 1
                bucket["points_total"] += float(spread_points)

            analysis = parity_module.build_analysis(
                candles_by_timeframe, bar["time"], canonical,
                quote=parity_quote,
            )

            verdict = parity_module.decide(
                analysis, canonical,
                score_threshold=score_threshold,
                quote=parity_quote,
                # The decision is about this bar, not about today.
                when=datetime.datetime.fromtimestamp(
                    bar["time"], datetime.timezone.utc
                ),
                # THE ONLY CHANGE IN THIS FILE.
                #
                # A backtest has no feed to be late from, so gate 0's
                # timestamp and age checks cannot apply to simulated
                # bars. It is exempt from those two checks ONLY - the
                # error check and the provider check still run - and
                # the exemption is written into the verdict's reasons
                # so it is visible in every backtest result rather than
                # being a silent relaxation.
                data_source="SIMULATED",
            )

            if verdict["ok"]:
                results["signals_taken"] += 1

            else:
                results["skipped_no_signal"] += 1

                # ---- SHADOW -------------------------------------
                #
                # After the refusal has already been decided, and only
                # if a ledger was handed in. Nothing below this line
                # can affect the verdict above it: the ledger is a
                # separate object, holds no broker, and its results
                # are stored under results["shadow"].
                #
                # When shadow_ledger is None - which is the default and
                # every baseline run - none of this runs at all.
                if shadow_ledger is not None and \
                        verdict.get("blocking_rule") == "ENTRY_LOCATION":
                    shadow_ledger.consider(
                        verdict, current, spread_points, spread_source,
                    )

            if verdict["ok"]:
                signal = {
                    "direction": verdict["direction"],
                    "score": verdict["score"],
                    "bias": verdict["bias"],
                    "patterns": verdict.get("patterns") or [],
                    "support": (
                        analysis.get("key_levels", {}).get("support") or {}
                    ).get("price"),
                    "resistance": (
                        analysis.get("key_levels", {}).get("resistance")
                        or {}
                    ).get("price"),
                    "atr": verdict.get("atr"),
                }

            results["provenance"] = "parity"

        else:
            for timeframe in timeframes:
                series = candles[:i + 1]

                signal = build_signal(
                    series, canonical, score_threshold
                )

                if signal:
                    break

            results["provenance"] = "single_timeframe"

        if not signal:
            continue

        plan = _plan(canonical, signal, current, risk_percent)

        if not plan:
            results["insufficient_risk"] += 1
            continue

        if plan["lots"] <= 0:
            results["insufficient_risk"] += 1
            continue

        position = broker.open_position(
            canonical=canonical,
            direction=plan["direction"],
            lots=plan["lots"],
            # The mid. The broker charges half the spread and the
            # slippage on this leg; charging it here as well was a
            # double-count that made the entry cost 1.5 spreads while
            # the exit cost 0.5.
            #
            # The spread itself is passed through instead, in pips, so
            # the broker uses the BAR's measured spread on both legs
            # rather than the instrument's configured one. Round trip
            # is now exactly one spread plus two slippages.
            mid_price=current["close"],
            spread_pips=spread_pips_for_broker,
            stop_loss=plan["stop_loss"],
            take_profit=plan["take_profit"],
            pattern_names=signal["patterns"],
        )

        # None means the risk governor refused. Unreachable on a
        # backtest broker, which is ungoverned by design - a backtest
        # opens hundreds of positions and the daily trade ceiling is a
        # statement about a real session, not a historical one - but
        # handled rather than assumed, because simulate() is reachable
        # with the live broker by any caller that passes one in.
        if position is None:
            results["blocked_by_risk"] = (
                results.get("blocked_by_risk", 0) + 1
            )

            continue

        results["trades"].append({
            "ticket": position.ticket,
            "time": current["time"],
            "direction": position.direction,
            "lots": position.lots,
            "entry": position.entry,
            "score": signal["score"],
            "patterns": signal["patterns"],
        })

    # Anything still open when the data ends.
    #
    # These are not closed trades. A position left open at the end of
    # the sample is censored: it had not reached its target and had
    # not hit its stop, and where it would have gone next is unknown
    # precisely because the data stops there. Force-closing it at the
    # last close and counting that as a realised result attributes to
    # the strategy an outcome that was decided by where the series
    # was truncated.
    #
    # Measured on gold H4, one such trade contributed +403.86 of a
    # +638.01 result - 63% of the apparent profit - from a close that
    # was not a target hit and not a stop.
    #
    # So they are marked, priced for information, and reported
    # separately from the statistics rather than inside them.
    if candles:
        last = candles[-1]

        results["censored"] = [
            {
                "ticket": position.ticket,
                "direction": position.direction,
                "lots": position.lots,
                "entry": position.entry,
                "stop_loss": position.stop_loss,
                "take_profit": position.take_profit,
                "opened_at": position.opened_at,
                "unrealised_at_end": round(position.unrealised(), 2),
                "r_at_end": position.r_multiple(),
                "reason": (
                    "Still open when the data ended. Neither the target "
                    "nor the stop was reached, so this trade has no "
                    "known outcome and is excluded from the statistics."
                ),
            }
            for position in broker.open_positions()
            if position.canonical == canonical
        ]

        broker.close_all({canonical: last["close"]}, END_OF_DATA)

        if shadow_ledger is not None:
            shadow_ledger.close_all(last, END_OF_DATA)

            # Everything the ledger produced goes under ONE key that
            # no existing report reads. A shadow figure can therefore
            # never be summed into a trade statistic by accident, which
            # is the failure this whole module exists to prevent.
            from paper import shadow as shadow_module

            results["shadow"] = {
                "label": shadow_module.SHADOW,
                "is_hypothetical": True,
                "trades": [t.as_dict() for t in shadow_ledger.closed],
                "by_blocker": shadow_module.summarise(shadow_ledger.closed),
                "not_closed": len(shadow_ledger.opened),
                "skipped": dict(shadow_ledger.skipped),
                "totals": {
                    "n": len(shadow_ledger.closed),
                    "net_profit": round(
                        sum(t.net_profit for t in shadow_ledger.closed), 2
                    ),
                    "r_total": round(
                        sum((t.r or 0.0) for t in shadow_ledger.closed), 4
                    ),
                },
            }

            # Optional sink, so a runner that cannot be modified can
            # still collect the ledger. The walk-forward report is under
            # tools/ and out of bounds, so the results are handed over
            # through a file path in the environment instead of a new
            # parameter it would never pass.
            #
            # Appends one JSON line per fold. Nothing reads this unless
            # someone asked for it by setting the variable.
            _out = os.environ.get("ALGOCORTEX_SHADOW_OUT")
            if _out:
                try:
                    import json

                    _payload = dict(results["shadow"])
                    _payload["fold_canonical"] = canonical
                    _payload["bars"] = len(candles)
                    _payload["profile_source"] = results.get("spread_source")
                    _payload["profile_bars"] = results.get(
                        "spread_profile_bars"
                    )
                    _payload["modelled_bars"] = (
                        results.get("spread_model") or {}
                    ).get("bars", 0)
                    with open(_out, "a", encoding="utf-8") as _handle:
                        _handle.write(json.dumps(_payload, default=str) + "\n")
                except Exception:
                    pass

    # Put the gate back. Leaving it patched would make every LATER
    # caller - including the live bot in the same process - trade a
    # counterfactual without knowing it.
    if _decision_module is not None:
        _decision_module.entry_location.check = _entry_original

    results["counterfactual"] = {
        "relax_at_resistance": bool(relax_at_resistance),
        "daily_loss_cap": bool(daily_loss_cap),
        "daily_loss_capped_out": capped_out,
        "max_daily_loss_percent": config.MAX_DAILY_LOSS_PERCENT,
    }

    return results


def _plan(canonical, signal, candle, risk_percent):
    """
    Stop, target and size for a backtested entry.

    Uses the same arithmetic as the live path: risk a fixed
    percentage, place the stop beyond structure with an ATR buffer,
    and require the configured reward-to-risk.
    """
    from risk.sizing import symbol_economics

    spec = config.INSTRUMENTS.get(canonical, {})

    pip_size = float(spec.get("pip") or 0.0001)
    pip_value = float(spec.get("pip_value") or 0)
    contract = float(spec.get("contract") or 1)
    digits = int(spec.get("digits") or 2)

    entry = candle["close"]
    direction = signal["direction"]
    atr = signal.get("atr")
    support = signal.get("support")
    resistance = signal.get("resistance")

    # Stop placement.
    buffer = (atr * 0.5) if atr else 0

    if direction == "BUY":
        if support is not None and support < entry:
            distance = entry - (support - buffer)
        else:
            distance = (atr * 1.5) if atr else (10 * pip_size)

        stop = entry - distance
    else:
        if resistance is not None and resistance > entry:
            distance = (resistance + buffer) - entry
        else:
            distance = (atr * 1.5) if atr else (10 * pip_size)

        stop = entry + distance

    # A minimum stop, so ordinary fluctuation does not clip it.
    minimum = 10 * pip_size

    if abs(entry - stop) < minimum:
        adjusted = minimum
        stop = (
            entry - adjusted if direction == "BUY" else entry + adjusted
        )

    stop_distance = abs(entry - stop)

    if stop_distance <= 0:
        return None

    reward_risk = config.MIN_REWARD_RISK
    target_distance = stop_distance * reward_risk

    target = (
        entry + target_distance
        if direction == "BUY"
        else entry - target_distance
    )

    # Sizing.
    risk_amount = broker_equity() * (risk_percent / 100.0)
    stop_pips = stop_distance / pip_size

    if stop_pips <= 0 or pip_value <= 0:
        return None

    lots = risk_amount / (stop_pips * pip_value)

    # Bounds, from the same place production reads them.
    #
    # This used to clamp against config.FALLBACK_MIN_LOT and
    # config.FALLBACK_MAX_LOT directly, which is the fallback used
    # when no terminal is attached. The consequence was that a
    # backtest could size a gold position up to 100 lots while the
    # instrument's own ceiling is 0.2 - a 500x disagreement that no
    # test caught, because every test compared the simulator against
    # itself rather than against the sizing engine it was meant to
    # mirror.
    #
    # risk.sizing.symbol_economics() returns the broker's own
    # volume_min / volume_max / volume_step when a terminal is
    # reachable and the config values when it is not, which is
    # precisely the fallback semantics that were being bypassed.
    #
    # The per-instrument max_lots cap is applied on top. Production
    # applies it after sizing, where it can only reduce risk, and so
    # does this.
    economics = symbol_economics(canonical)

    floor = float(economics.get("volume_min") or config.FALLBACK_MIN_LOT)
    ceiling = float(economics.get("volume_max") or config.FALLBACK_MAX_LOT)
    step = float(economics.get("volume_step") or 0.01)

    instrument_cap = spec.get("max_lots")

    if instrument_cap is not None:
        ceiling = min(ceiling, float(instrument_cap))

    lots = max(floor, min(lots, ceiling))

    # Floor to the broker's own lot step, not a hardcoded 0.01.
    if step > 0:
        lots = (int(lots / step)) * step
        lots = max(lots, floor)

    return {
        "direction": direction,
        "lots": lots,
        "stop_loss": round(stop, digits),
        "take_profit": round(target, digits),
        "risk_reward": reward_risk,
        "entry": entry,
    }


def broker_equity():
    try:
        from paper.broker import get_broker

        return get_broker().equity()

    except Exception:
        return config.PAPER_STARTING_BALANCE


# ============================================================
# REPORT
# ============================================================

def report(canonical, trades, closed_positions, censored=None):
    """
    Turn raw fills into performance figures.

    Profit factor, expectancy and drawdown are the three that
    actually matter. A win rate on its own says almost nothing: a
    strategy that wins 30% of trades at 3R each is very profitable,
    and one that wins 80% at 0.25R is not.

    Censored trades are excluded
    -----------------------------

    A position still open when the data ends has no known outcome: it
    neither reached its target nor hit its stop. It is excluded from
    every statistic here and reported on its own, because counting it
    means the number depends on where the series was truncated. On
    gold H4 that single artefact was 63% of the apparent profit.

    The exclusion happens inside this function rather than at the
    call site so that no caller can accidentally include them, and so
    that the exclusion cannot be quietly undone by a new caller.
    """
    all_positions = list(closed_positions or [])

    forced = [
        p for p in all_positions
        if p.get("close_reason") == END_OF_DATA
    ]

    counted = [
        p for p in all_positions
        if p.get("close_reason") != END_OF_DATA
    ]

    censored_unrealised = 0.0

    for row in censored or []:
        try:
            censored_unrealised += float(
                row.get("unrealised_at_end") or 0.0
            )

        except (TypeError, ValueError):
            continue

    base = {
        "canonical": canonical,
        "label": (config.INSTRUMENTS.get(canonical) or {}).get(
            "label", canonical
        ),
        "total": len(counted),
        "wins": 0,
        "losses": 0,
        "win_rate": 0.0,
        "net_profit": 0.0,
        "average_profit": 0.0,
        "gross_profit": 0.0,
        "gross_loss": 0.0,
        "profit_factor": None,
        "expectancy": 0.0,
        "max_drawdown": 0.0,
        "total_pips": 0.0,
        "by_reason": [],
        "censored": {
            "count": len(censored or []) or len(forced),
            "forced_closes": len(forced),
            "unrealised_at_end": round(censored_unrealised, 2),
            "note": (
                "Still open when the data ended. Neither target nor "
                "stop was reached, so the outcome is unknown. Excluded "
                "from every figure above."
            ),
        },
    }

    if not counted:
        return base

    wins = [p for p in counted if p["profit"] > 0]
    losses = [p for p in counted if p["profit"] < 0]

    gross_profit = sum(p["profit"] for p in wins)
    gross_loss = abs(sum(p["profit"] for p in losses))

    net = sum(p["profit"] for p in counted)

    # Drawdown from a running peak.
    peak = 0.0
    running = 0.0
    max_drawdown = 0.0

    for position in counted:
        running += position["profit"]
        peak = max(peak, running)
        max_drawdown = max(max_drawdown, peak - running)

    total = len(counted)

    base.update({
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round((len(wins) / total) * 100, 1),
        "net_profit": round(net, 2),
        "average_profit": round(net / total, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "profit_factor": (
            round(gross_profit / gross_loss, 2) if gross_loss else None
        ),
        "expectancy": round(net / total, 2),
        "max_drawdown": round(max_drawdown, 2),
        "total_pips": round(
            sum(p.get("profit_pips", 0) for p in counted), 1
        ),
        "by_reason": _by_reason(counted),
    })

    return base


def _by_reason(closed_positions):
    """Where the money came from and went, by exit reason."""
    grouped = {}

    for position in closed_positions:
        reason = position.get("close_reason") or "UNKNOWN"

        entry = grouped.setdefault(reason, {
            "reason": reason,
            "count": 0,
            "net": 0.0,
        })

        entry["count"] += 1
        entry["net"] += position["profit"]

    for entry in grouped.values():
        entry["net"] = round(entry["net"], 2)

    return list(grouped.values())
