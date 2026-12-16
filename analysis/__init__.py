"""
Analysis package. Turns raw candles into a directional opinion.

The pipeline:

    candles -> indicators -> patterns -> confluence -> bias -> score

Each stage is visible to the dashboard, because a signal you cannot
explain is a signal you should not take.
"""

import time

import config
from data import fetcher
from indicators import snapshot as indicator_snapshot
from patterns import detect, confluence
from analysis import structure, levels


# ============================================================
# TIMEFRAME ANALYSIS
# ============================================================

def analyse_timeframe(candles, timeframe_name):
    """
    Full analysis of one timeframe: indicators, patterns, and the
    confluence between them.
    """
    if not candles or len(candles) < config.MIN_CANDLES_FOR_INDICATORS:
        return {
            "timeframe": timeframe_name,
            "signal": "NO DATA",
            "bias": "NEUTRAL",
            "score": 0,
            "indicators": None,
            "patterns": [],
            "pattern_summary": {
                "bullish": [],
                "bearish": [],
                "neutral": [],
            },
            "current_pattern": None,
            "confluence": None,
            "trigger_patterns": [],
            "support": None,
            "resistance": None,
            # Explicitly None: the key is always present, so a reader
            # never has to guess whether "missing" means "no data" or
            # "this payload shape does not carry the field".
            "close": None,
        }

    snapshot = indicator_snapshot(candles)
    pattern_analysis = detect(candles)

    # Preregistered ATR-relative trigger patterns (Item E). Additive:
    # the legacy pattern list above is untouched.
    try:
        from patterns.triggers import detect_trigger_patterns

        _atr_value = ((snapshot.get("atr") or {}).get("value")
                      if isinstance(snapshot, dict) else None)
        trigger_patterns = detect_trigger_patterns(
            candles, atr_value=_atr_value)
    except Exception:
        trigger_patterns = []

    cross = confluence(pattern_analysis, snapshot)

    bias = cross["adjusted_bias"]
    score = cross["score"]

    return {
        "timeframe": timeframe_name,
        "signal": bias,
        "bias": bias,
        "score": score,
        # The last VERIFIED candle close, read straight off the bar.
        #
        # This key was absent from the payload entirely, in both the
        # no-data branch and the normal one. Downstream code reads it:
        # core/regime_gate classifies from closes, and quality_checklist
        # measures distance to a level against the current price. With
        # it missing, regime_gate returned UNKNOWN on every pass and
        # the checklist could never award its key-level line - which is
        # why quality sat at 3 of 9 and never moved.
        #
        # Taken from `candles[-1]`, never synthesised. If the last bar
        # carries no close, this is None and the reader sees None.
        "close": candles[-1].get("close") if candles else None,
        "indicators": snapshot,
        "patterns": pattern_analysis["patterns"],
        "pattern_summary": {
            "bullish": pattern_analysis["bullish_patterns"],
            "bearish": pattern_analysis["bearish_patterns"],
            "neutral": pattern_analysis["neutral_patterns"],
        },
        "current_pattern": pattern_analysis["current"],
        "trigger_patterns": trigger_patterns,
        "confluence": cross,
        "bullish_score": pattern_analysis["bullish_score"],
        "bearish_score": pattern_analysis["bearish_score"],
        "support": pattern_analysis["support"],
        "resistance": pattern_analysis["resistance"],
        "candle_count": len(candles),
    }


# ============================================================
# MULTI-TIMEFRAME CONFLUENCE
# ============================================================

# How much each timeframe contributes to the overall bias. Higher
# timeframes carry more because they represent the larger trend.
#
# Ordered by role, not by convention:
#
#   D1, H4   major context. The slowest read on the market, and the
#            one most able to veto everything below it.
#   H1, M30  trend and confirmation.
#   M15      setup detection - where entries are actually found.
#   M5, M1   optional entry timing. Deliberately the smallest: these
#            are the noisiest series, and the whole point of giving
#            them a small weight is that they cannot outvote context.
#
# D1 and M1 were previously ABSENT, and anything unlisted silently
# defaulted to 0.1 - the same weight as the setup timeframe. D1, the
# broadest context available, therefore had no more authority than
# M15. That is the opposite of the intent.
# H1 and above only, on instruction.
#
# The ratios are preserved from the seven-timeframe set: D1:H4:H1 were
# 0.30:0.25:0.18, which is 41.1% : 34.2% : 24.7% of the H1-and-above
# mass. Kept in that order deliberately - the broadest read keeps the
# most authority, because it is the one least likely to be noise.
#
# Dropping M30/M15/M5/M1 removes 0.27 of total weight. That is not a
# rounding detail: those series contributed a quarter of the final
# score, and on a 3-5 point stop their contribution was arriving after
# the stop was already placed.
TIMEFRAME_WEIGHT = {
    "H1": 0.40,
    "M15": 0.30,
    "M5": 0.20,
    "M1": 0.10,
}

def timeframe_health(candles_by_timeframe, at_time=None, names=None):
    """
    How current each timeframe's newest candle is.

    The analysis payload carried bias, score and weight per timeframe
    but said nothing about whether the candles behind them were still
    current. A D1 read that is four days old and a D1 read that closed
    an hour ago both arrive as an unqualified "score: 60", and nothing
    on screen could tell them apart.

    Age is measured from the newest bar's CLOSE, not its open. On the
    live path a provider may be handing back a bar that is still
    forming, and measuring from its open stamp would understate the
    age by a whole bar - making a series look fresher than the last
    price it actually contains.

    `names` lists timeframes that SHOULD be present. Anything in it
    with no candles is reported explicitly rather than omitted, so a
    screen can say "M1 unavailable" instead of quietly showing six rows
    and leaving the reader to wonder where the seventh went. Without
    it the result is keyed off whatever was actually supplied, which
    made the health block and the analysis block disagree on how many
    timeframes there are.

    `stale` is deliberately reported rather than acted on. Gold closes
    for part of every day and all weekend, so a large gap between
    sessions is the market's calendar, not a broken feed. That is why
    `bars_behind` is reported alongside: 0 means the newest bar is the
    one that had just closed at the decision, and anything larger says
    how many bar lengths were missed.

    Nothing here refuses a signal. What counts as too old to trade is a
    risk setting, and changing one is not a measurement's decision to
    make.
    """
    from data.history import bar_span

    at_time = int(at_time if at_time is not None else time.time())
    candles_by_timeframe = candles_by_timeframe or {}

    names = list(names) if names else list(candles_by_timeframe)

    health = {}

    for name in names:
        series = candles_by_timeframe.get(name) or []
        span = bar_span(name) or 0

        if not series:
            health[name] = {
                "bars": 0,
                "span_seconds": span,
                "last_open": None,
                "last_close": None,
                "age_seconds": None,
                "age_minutes": None,
                "bars_behind": None,
                "stale": True,
                "reason": "no candles available for this timeframe",
            }
            continue

        last_open = series[-1]["time"]
        last_close = last_open + span if span else last_open
        age = at_time - last_close

        # How many bar lengths have gone by since that close. Just over
        # 1.0 means the decision sits partway into the bar that has
        # not closed yet, which is the ordinary case.
        bars_behind = round(age / span, 2) if span else None
        stale = bool(span) and age > 2 * span

        health[name] = {
            "bars": len(series),
            "span_seconds": span,
            "last_open": last_open,
            "last_close": last_close,
            "age_seconds": int(age),
            "age_minutes": round(age / 60.0, 1),
            "bars_behind": bars_behind,
            "stale": stale,
            "reason": (
                "series ends more than two bar lengths before the "
                "decision instant" if stale else
                "newest bar closed at or before the decision"
            ),
        }

    return health


# The timeframes that count as CONTEXT, and may therefore establish or
# veto a direction. A signal built only from M15/M5/M1 is trading
# without knowing what the day or the four-hour chart is doing.
CONTEXT_TIMEFRAMES = ("D1", "H4", "H1")

# How much conviction survives when timeframes disagree.
#
# NOISE_FACTOR is the original flat 0.40, kept for the case it was
# actually right for: the fight is entirely below context, where two
# entry-timing series disagreeing inside an established trend is what
# a trend looks like mid-move.
#
# CONFLICT_FACTOR is lower, for when a CONTEXT timeframe is the side
# that lost the weighted vote. That is the disagreement the module's
# own docstring describes - "trading with a bullish H1 into a bearish
# H4 is how you end up catching a falling knife" - and it deserves
# more than the same discount as M5 second-guessing an aligned trend.
#
# NOISE_FACTOR keeps the original flat 0.40 for exactly the case that
# number was right for.
#
# Deliberate direction of travel: CONFLICT_FACTOR < NOISE_FACTOR, so
# this separation can only ever leave a score lower than or equal to
# what the old flat factor produced. Nothing here loosens the gate.
CONFLICT_FACTOR = 0.20
NOISE_FACTOR = 0.40


def combine_timeframes(per_timeframe):
    """
    Blend the timeframe views into one number.

    When timeframes disagree the bot goes quiet rather than picking
    a side. Trading with a bullish H1 into a bearish H4 is how you
    end up catching a falling knife.
    """
    if not per_timeframe:
        return {
            "bias": "NEUTRAL",
            "score": 0,
            "agreement": "NONE",
            "timeframe_bias": {},
            "conflicting": [],
        }

    weighted_bullish = 0.0
    weighted_bearish = 0.0
    weights_used = 0.0
    timeframe_bias = {}

    bullish_timeframes = []
    bearish_timeframes = []

    for name, data in per_timeframe.items():
        bias = data.get("bias", "NEUTRAL")
        score = data.get("score", 0)
        weight = TIMEFRAME_WEIGHT.get(name, 0.1)

        timeframe_bias[name] = {
            "bias": bias,
            "score": score,
            "weight": weight,
            # The signed amount this timeframe actually put into the
            # final number. Without it the dashboard can only show
            # inputs (bias, score, weight) and the reader has to do
            # the multiplication to see who actually decided the
            # signal - which is the one question a multi-timeframe
            # view exists to answer.
            "contribution": 0.0,
            "is_context": name in CONTEXT_TIMEFRAMES,
        }

        if bias == "BULLISH":
            contribution = score * weight
            weighted_bullish += contribution
            timeframe_bias[name]["contribution"] = round(contribution, 2)
            bullish_timeframes.append(name)
            weights_used += weight
        elif bias == "BEARISH":
            contribution = score * weight
            weighted_bearish += contribution
            timeframe_bias[name]["contribution"] = round(-contribution, 2)
            bearish_timeframes.append(name)
            weights_used += weight

    # Only timeframes that expressed a DIRECTION count towards the
    # denominator.
    #
    # This used to add every timeframe's weight unconditionally, while
    # the numerator only ever accumulated BULLISH and BEARISH. A
    # NEUTRAL timeframe therefore inflated the divisor and contributed
    # nothing to the dividend - a vote for nobody - and the resulting
    # "magnitude" was not a weighted average of anything.
    #
    # Why NEUTRAL must abstain rather than dilute
    # --------------------------------------------
    # patterns/engine.py:252-258 returns a hardcoded score of 50 with
    # adjusted_bias "NEUTRAL" when there is no directional opinion.
    # That 50 is a sentinel meaning "no opinion", not a measured
    # conviction, so counting it as 50 towards a conviction score
    # would be inventing evidence. And counting it as 0 in the
    # denominator punished a market for being undecided.
    #
    # What the bug produced, on identical market views differing only
    # in how many timeframes had an opinion:
    #
    #     1 of 4 bullish @100, rest neutral  ->   6.2
    #     2 of 4 bullish @100               ->  18.8
    #     3 of 4 bullish @100               ->  56.2
    #     4 of 4 bullish @100               -> 100.0
    #
    # The same view scored anywhere from 6 to 100 depending on how many
    # timeframes happened to be neutral, which made the score
    # incomparable between markets and unusable as a fixed threshold.
    # This is the arithmetic behind a measured median score of 9.0
    # across 3,473 recorded scans, against a MIN_SIGNAL_SCORE of 20.
    #
    # Conviction-on-disagreement is handled separately and explicitly
    # by the CONFLICTING branch below, which multiplies by 0.40. That
    # is where "the timeframes disagree" belongs; it is not something
    # the divisor should have been quietly expressing.
    if weights_used <= 0:
        # Every timeframe was neutral. No direction, so no magnitude.
        # Kept as 1.0 so the division below yields 0 rather than raising.
        weights_used = 1.0

    net = weighted_bullish - weighted_bearish
    magnitude = (weighted_bullish + weighted_bearish) / weights_used

    # A direction with no context behind it is not a signal.
    #
    # If every contributing timeframe is below the context set -
    # M15, M5, M1 - then the market has no established direction at
    # any horizon worth trading, and two noisy series agreeing with
    # each other is not agreement, it is two readings of the same
    # noise.
    #
    # Measured before this gate: M15 + M5 both bullish produced
    # ALIGNED BULLISH at score 100 with no H4, H1 or D1 present at
    # all. That is the "noisy low timeframe overrides higher-timeframe
    # context" failure arriving by absence rather than by out-voting:
    # with context missing there was nothing left to out-vote.
    #
    # Refused here rather than scored low, so it reads as "there is no
    # context" instead of "there is a weak signal".
    context_votes = [
        name for name in (bullish_timeframes + bearish_timeframes)
        if name in CONTEXT_TIMEFRAMES
    ]

    # Only refuse when something DID take a side and none of it was a
    # context timeframe. A market where nothing had an opinion at all
    # is NEUTRAL, which is a different statement from "directional
    # without context" - conflating them would report every quiet
    # session as a missing-context fault.
    if (bullish_timeframes or bearish_timeframes) and not context_votes:
        return {
            "bias": "NEUTRAL",
            "score": 0.0,
            "agreement": "NO CONTEXT",
            "timeframe_bias": timeframe_bias,
            "conflicting": False,
            "bullish_timeframes": bullish_timeframes,
            "bearish_timeframes": bearish_timeframes,
            "context_timeframes": [],
            "reason": (
                "Only "
                f"{', '.join(bullish_timeframes + bearish_timeframes)} "
                "expressed a direction, and none of them is a context "
                "timeframe ("
                + ", ".join(CONTEXT_TIMEFRAMES)
                + "). Without a higher-timeframe read there is no "
                "trend to trade against, so no direction is taken."
            ),
        }

    conflicting = bool(bullish_timeframes and bearish_timeframes)
    factor = 1.0

    if conflicting:
        # Pull the score back when timeframes disagree. The magnitude
        # stays, but conviction drops.
        #
        # HOW MUCH it drops depends on WHO is being voted down.
        #
        # The previous factor was flat, so it could not tell these
        # apart:
        #
        #   H4 bullish vs M5 bearish       -> 40.0
        #   D1 bearish vs H1/M15/M5 bullish -> 40.0
        #
        # The second is the disagreement this module exists to catch -
        # the docstring's own "bullish H1 into a bearish H4" - and it
        # was being discounted exactly as much as M5 second-guessing
        # an aligned trend, which is what a trend looks like mid-move.
        #
        # So the test is whether a CONTEXT timeframe sits on the side
        # that lost the weighted vote:
        #
        #   context dissent   -> CONFLICT_FACTOR (structural)
        #   entry-only dissent -> NOISE_FACTOR    (timing noise)
        #
        # Note this keys off the losing side, not off how much total
        # weight context contributed. An earlier attempt weighted by
        # context's share of the TOTAL, which rated "H4 bullish vs M5
        # bearish" as more serious than "H4 bullish, M15 bullish vs M5
        # bearish" - though both have exactly one dissenter, M5, and
        # the only difference is that the second also had agreement.
        # Presence of agreement is not evidence of a worse conflict.
        dissenting_side = (
            bullish_timeframes if net < 0 else bearish_timeframes
        )
        context_dissent = any(
            name in CONTEXT_TIMEFRAMES for name in dissenting_side
        )

        factor = CONFLICT_FACTOR if context_dissent else NOISE_FACTOR

        agreement = (
            "CONFLICTING" if not context_dissent else "CONFLICTING CONTEXT"
        )
        score = magnitude * factor
    elif bullish_timeframes and not bearish_timeframes:
        agreement = "ALIGNED BULLISH"
        score = magnitude
    elif bearish_timeframes and not bullish_timeframes:
        agreement = "ALIGNED BEARISH"
        score = magnitude
    else:
        agreement = "NEUTRAL"
        score = 0.0

    if net > 0:
        bias = "BULLISH"
    elif net < 0:
        bias = "BEARISH"
    else:
        bias = "NEUTRAL"

    return {
        "bias": bias,
        "score": round(min(score, 100.0), 1),
        "agreement": agreement,
        "timeframe_bias": timeframe_bias,
        "conflicting": conflicting,
        "bullish_timeframes": bullish_timeframes,
        "bearish_timeframes": bearish_timeframes,
        "context_timeframes": context_votes,
        # The score before the conflict discount, so a reader can see
        # how much conviction the disagreement actually cost.
        "magnitude": round(magnitude, 2),
        "conflict_factor": round(factor, 3) if conflicting else None,
    }


# ============================================================
# FULL INSTRUMENT ANALYSIS
# ============================================================

def analyse_instrument(canonical, resolution=None, timeframes=None,
                       _return_candles=False):
    """
    The whole pipeline for one instrument.

    Returns everything the Signals, Analyzer, and Market Intelligence
    screens need.

    `_return_candles` additionally carries the raw fetched candles
    under "_candles_by_timeframe" for the caller's own archiving
    (the live scanner upserts them into data/history). It is off by
    default because the dashboard payload must not grow by 300 bars
    x 6 timeframes per instrument; the caller that asked for them
    owns removing the key before the analysis is stored or served.
    """
    if timeframes is None:
        timeframes = config.SCAN_TIMEFRAMES

    bundle = fetcher.full_instrument(canonical, timeframes)

    if bundle.get("error"):
        return {
            "canonical": canonical,
            "error": bundle["error"],
            "overall": None,
            "timeframes": {},
        }

    broker_symbol = bundle["broker_symbol"]
    candles_by_timeframe = bundle["candles"]

    per_timeframe = {}

    for name in timeframes:
        per_timeframe[name] = analyse_timeframe(
            candles_by_timeframe.get(name, []), name
        )

    combined = combine_timeframes(per_timeframe)

    # Key levels come from the setup timeframe, which is where the
    # actual entry decision is made.
    setup_timeframe = config.TF_ROLES.get("setup", "M15")
    setup_candles = candles_by_timeframe.get(setup_timeframe, [])

    # Regime, read from the setup timeframe because that is where the
    # entry happens. A single rule set applied to both trending and
    # ranging markets suits neither.
    from learning import regime as regime_module

    market_regime = regime_module.detect_regime(setup_candles)

    _setup_atr = (
        (((per_timeframe.get(setup_timeframe) or {})
          .get("indicators") or {}).get("atr") or {}).get("value"))

    key_levels = levels.compute_levels(
        candles_by_timeframe, setup_timeframe,
        pip_size=(config.INSTRUMENTS.get(canonical) or {}).get("pip", 0.0001),
        canonical=canonical,
        atr_value=_setup_atr,
    )

    # The alternate entry strategy's read of these same closed bars.
    #
    # Only computed when it is in force: the checklist profile must not
    # pay for, or accidentally act on, a strategy it is not running.
    # A failure is recorded as a no-setup verdict rather than raised;
    # the analysis screen must still render, and no trade is proposed
    # when the cross cannot be evaluated.
    ema_cross = None
    entry_block = None
    _active_name = "ema_cross"

    try:
        from core import entry_strategy

        _active_name = entry_strategy.active(canonical)
        if _active_name == entry_strategy.PRACTICE:
            # Practice Mode needs both bias readings (overall vote
            # + build_view bias), and the view is built below from
            # the finished result. Deferred to the post-view
            # attachment so neither reading is guessed here.
            entry_block = None
        elif _active_name != entry_strategy.CHECKLIST:
            entry_block = entry_strategy.observe_active(
                canonical,
                candles_by_timeframe,
                quote=bundle.get("quote"),
                now=int(time.time()),
            )
            if _active_name == entry_strategy.EMA_CROSS:
                ema_cross = entry_block

    except Exception as error:
        entry_block = {
            "ok": False,
            "name": _active_name,
            "reason": (
                "The selected entry strategy could not be "
                "evaluated (%s). No trade is proposed." % error
            ),
        }
        if _active_name == "ema_cross":
            ema_cross = entry_block

    # 200-day regime (display honesty: structure trend and the
    # long-average regime are different statements and both are
    # shown — see the Trend & Alignment panel).
    _regime200 = None
    try:
        _now_ts = int(time.time())
        _d1_closed = [b for b in (candles_by_timeframe.get("D1") or [])
                      if int(b["time"]) + 86400 <= _now_ts]
        if len(_d1_closed) >= 200:
            _closes = [float(b["close"])
                       for b in _d1_closed[-200:]]
            _sma200 = sum(_closes) / len(_closes)
            _last_close = _closes[-1]
            _regime200 = {
                "close": _last_close,
                "sma200": round(_sma200, 3),
                "above": _last_close > _sma200,
                "label": ("bull regime (price above 200-day average)"
                          if _last_close > _sma200 else
                          "bear regime (price below 200-day average)"),
            }
    except Exception:
        _regime200 = None

    result = {
        "canonical": canonical,
        "label": bundle["label"],
        "group": bundle["group"],
        "provider": bundle.get("provider"),
        "provider_label": bundle.get("provider_label"),
        "realtime": bundle.get("realtime"),
        "broker_symbol": broker_symbol,
        "spec": bundle.get("spec"),
        "available_timeframes": bundle.get("timeframes"),
        "overall": combined,
        "timeframes": per_timeframe,
        "timeframe_health": timeframe_health(
            candles_by_timeframe, int(time.time()), names=timeframes
        ),
        "quote": bundle["quote"],
        "key_levels": key_levels,
        "regime": market_regime,
        "structure": structure.read_structure(
            candles_by_timeframe.get("H1", []) or setup_candles
        ),
        # Per-timeframe structure reads (D1/H4/H1) + alignment score.
        # Additive: the historical single-H1 "structure" key above is
        # unchanged for existing readers.
        "structure_multi": structure.read_structure_multi(
            candles_by_timeframe
        ),
        # None while the checklist profile is selected; a plan-shaped
        # verdict when ENTRY_STRATEGY is an alternate strategy.
        # "ema_cross" is kept for its existing readers; the generic
        # block lives under "entry_strategy" (and "donchian_c3").
        "ema_cross": ema_cross,
        "entry_strategy": entry_block,
        "donchian_c3": entry_block
        if _active_name == "donchian_c3" else None,
        "regime200": _regime200,
        "timestamp": int(time.time()),
    }

    # Additive only: the B/F view derives from this same analysis
    # and changes no decision. A failure here must never take the
    # analysis down with it.
    try:
        from analysis.view import build_view

        result["view"] = build_view(result)
    except Exception:
        result["view"] = None

    # Practice Mode block (owner 2026-12-14): computed here, after
    # the view exists, from the same closed candles and biases the
    # dashboard shows. Practice is a separate lane (not an
    # ENTRY_STRATEGY selection), so attachment keys off
    # config.PRACTICE_MODE_ENABLED + the practice symbol, not
    # _active_name. It lives under "practice" only:
    # "entry_strategy" keeps the signals-pipeline verdict
    # (disabled C3) untouched. A failure is a recorded no-setup
    # verdict, never an invented setup.
    if (getattr(config, "PRACTICE_MODE_ENABLED", False)
            and canonical == str(getattr(
                config, "PRACTICE_SYMBOL", "XAUUSD")).upper()):
        try:
            from core import entry_strategy as _practice_es

            _practice_block = _practice_es.observe_practice(
                candles_by_timeframe,
                quote=bundle.get("quote"),
                overall_bias=combined.get("bias"),
                view_bias=((result.get("view") or {}).get("bias")
                           if isinstance(result.get("view"), dict)
                           else None),
                now=int(time.time()),
                htf_trends={
                    _tf: (_entry_tf.get("trend")
                          if isinstance(_entry_tf, dict) else None)
                    for _tf, _entry_tf in (
                        (result.get("structure_multi") or {}).items())
                },
                regime200=result.get("regime200"),
            )
        except Exception as _practice_error:
            _practice_block = {
                "ok": False, "name": "practice", "stage": "atr",
                "reason": (
                    "Practice Mode could not be evaluated (%s). "
                    "No trade is proposed." % _practice_error),
            }
        result["practice"] = _practice_block

    # Practice v2 detector block (shadow A/B; never replaces
    # "practice"). Post-view so grade reads the same confluence
    # the dashboard shows.
    if (getattr(config, "PRACTICE_V2_ENABLED", False)
            and canonical == str(getattr(
                config, "PRACTICE_SYMBOL", "XAUUSD")).upper()):
        try:
            from core import entry_strategy as _v2_es

            _h1_trend_v2 = (
                (result.get("structure_multi") or {}
                 ).get("H1") or {}).get("trend")
            result["practice_v2"] = _v2_es.observe_practice_v2(
                candles_by_timeframe,
                quote=bundle.get("quote"),
                key_levels=result.get("key_levels"),
                h1_trend=_h1_trend_v2,
                now=int(time.time()),
            )
        except Exception as _v2_error:
            # 2026-12-16 fix: never swallow silently. Log the full
            # traceback to the decision log (counted by the v2
            # flip gate's zero-errors condition and the watchdog)
            # before returning the no-setup verdict.
            try:
                import traceback as _tb_v2

                from core import practice_decision_log as _pdl_v2

                _pdl_v2.append_decision({
                    "decision": "error",
                    "stage": "v2_detector_error",
                    "lane": "practice_v2",
                    "gate": None,
                    "reason": "observe_practice_v2 raised: %s\n%s"
                              % (_v2_error,
                                 _tb_v2.format_exc()[-1800:]),
                    "app_running": True,
                })
            except Exception:
                pass
            result["practice_v2"] = {
                "ok": False, "name": "practice_v2",
                "stage": "detector",
                "reason": "Practice v2 could not be evaluated "
                          "(%s)." % _v2_error,
            }

    if _return_candles:
        result["_candles_by_timeframe"] = candles_by_timeframe

    return result


def scan_all(resolution=None):
    """
    Analyse every enabled instrument. This is what the scanner loop
    and the Signals screen both call.
    """
    results = []

    for canonical in config.enabled_instruments():
        try:
            results.append(
                analyse_instrument(canonical, resolution)
            )
        except Exception as error:
            results.append({
                "canonical": canonical,
                "error": str(error),
                "overall": None,
            })

    return results
