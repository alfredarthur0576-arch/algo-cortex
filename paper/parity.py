"""
Paper - Production Parity
=========================

Run the PRODUCTION entry decision on historical candles.

Why this module exists
----------------------

Until now there have been two different signal paths, and they did not
agree:

    production   analysis.analyse_instrument builds a per-timeframe
                 report for M5/M15/H1/H4, combines them with
                 combine_timeframes, then gates on the score, the
                 session filters, entry_location.check and
                 risk_sizing.build_trade_plan.

    backtest     paper.simulator.build_signal looked at ONE timeframe,
                 took patterns.confluence's score directly, compared it
                 to the same MIN_SIGNAL_SCORE, and stopped.

Measured over 240 M15 bars of real gold history:

    backtest score  median 50.0   229/240 clear the threshold of 20
    production score median 37.3  152/240 clear it

The same number was being compared against the same threshold, but it
was two different quantities. Every backtest figure therefore described
a strategy the bot does not run, and no amount of tuning could have
reconciled them.

Parity by construction
----------------------

This module does not reimplement the decision. It assembles the SAME
inputs analysis.analyse_instrument assembles, from candles instead of
from the resolver, and then calls the SAME functions in the SAME order:

    analyse_timeframe -> combine_timeframes -> run_all_filters
        -> entry_location.check -> risk_sizing.build_trade_plan

If production changes, this changes with it, because it is calling it.

The one thing that cannot be identical
--------------------------------------

The live quote. A historical bar has no live spread, so the session
filter is given the spread the bar itself recorded, or the configured
baseline if it carries none. Everything else - the bars, the
indicators, the patterns, the levels, the regime - is the real
computation on real data.
"""

import bisect
from collections import OrderedDict
from datetime import datetime, timezone

import config

from data.history import bar_span

from analysis import analyse_timeframe, combine_timeframes
from core import session as session_filters
from risk import entry as entry_location
from core import regime_gate
from core import quality_checklist
from core.decision import evaluate_signal
from risk import sizing as risk_sizing


# ============================================================
# ALIGNMENT
# ============================================================

def align(candles_by_timeframe, at_time, limit=None):
    """
    Each timeframe truncated to the bars that existed at `at_time`.

    Time is the join key, not index. Two series of different
    timeframes have different lengths and different bar boundaries, so
    comparing indices would silently feed the backtest bars from the
    future - the single most effective way to manufacture an edge that
    is not there.

    `limit` caps how many bars are handed on, defaulting to
    config.CANDLES_PER_TIMEFRAME because that is what production
    fetches. data/fetcher.full_instrument asks the resolver for
    CANDLES_PER_TIMEFRAME bars per timeframe and nothing more, so the
    live pipeline analyses 300 M5 candles and not the 19,509 that sit
    in the history file.

    Passing the whole file changed the answer as well as the runtime:
    the indicator stack is computed over whatever it is given, so a
    longer series is a different series. The first run of the
    entry-location study did exactly that and was abandoned after six
    minutes of CPU on an O(n-squared) walk that was also measuring
    something production never sees.

    Capping matches production AND makes the walk linear.
    """
    if limit is None:
        limit = config.CANDLES_PER_TIMEFRAME

    aligned = {}

    for timeframe, series in (candles_by_timeframe or {}).items():
        if not series:
            aligned[timeframe] = []
            continue

        # A bar stamped T spans [T, T+span) and is only knowable
        # once that span has ELAPSED. Deciding at `at_time` may use
        # any bar whose close is at or before it, and no other.
        #
        # The previous version excluded only the bar stamped EXACTLY
        # at the decision, which is the forming bar only when the
        # instant happens to land on a bar boundary. At every other
        # instant one still-open bar survived on every timeframe.
        #
        # Measured over real gold, at instants deliberately off the
        # bar grid:
        #
        #     M5   95.9% of decisions leaked   up to    240s
        #     M15  95.9%                      up to    540s
        #     M30  97.2%                      up to   1380s
        #     H1  100.0%                      up to   3180s
        #     H4  100.0%                      up to  13980s
        #     D1  100.0%                      up to  85980s (23.9h)
        #
        # On a daily chart that is nearly a full day of future price
        # feeding the "major context" meant to veto lower-timeframe
        # noise. It is the same defect providers.platform_mt5.candles()
        # avoids live by starting at position 1: the backtest and the
        # live system disagreed about what a closed candle is.
        span = bar_span(timeframe)

        cut = bisect.bisect_right(_times(series), at_time)

        if span:
            # Usually this drops one bar. A loop rather than a bare
            # "if the last stamp equals at_time" is what makes the
            # rule correct at every instant rather than only at
            # boundaries, and handles several unclosed bars at once
            # when the series is coarser than the decision grid.
            while cut > 0 and series[cut - 1]["time"] + span > at_time:
                cut -= 1

        # The NEWEST `limit` bars, not the OLDEST.
        #
        # This took the first `limit` bars from the start of the
        # series, so a decision in October was handed H1 data ending
        # in July - up to three months stale - and every indicator,
        # swing and level computed from it described a market that
        # had already happened. It is the exact failure this module
        # exists to prevent, in the one place that could introduce
        # it.
        #
        # It was found by tracing one decision end to end: the aligned
        # window ended 2026-07-15 for a decision made 2026-10-02.
        # The tell was that the newest aligned bar was IDENTICAL for
        # every decision in the study regardless of its date.
        aligned[timeframe] = series[max(0, cut - limit):cut]

    return aligned


# Cached timestamps for a series, keyed by its id().
#
# The entry holds a reference to the series itself, and a hit is only
# accepted when that reference IS the series being asked about.
#
# Keying on id() alone is unsafe because CPython reuses the address of
# a freed object. A bundle that fell out of scope between two folds had
# its id handed straight to the next list, so `_times` returned one
# series' timestamps for a different series - and `bisect_right` on
# those returned a cut index beyond the end of the real list, raising
# IndexError on series[cut - 1]. Comparing the stored object with `is`
# turns that silent cross-wiring into a cache miss.
#
# Bounded with FIFO eviction so the retained references cannot grow
# without limit across a long run.
_TIMES = OrderedDict()
_TIMES_LIMIT = 64


def _times(series):
    """Cached timestamps for a series."""
    key = id(series)

    hit = _TIMES.get(key)
    if hit is not None and hit[0] is series:
        _TIMES.move_to_end(key)
        return hit[1]

    stamps = [bar["time"] for bar in series]

    _TIMES[key] = (series, stamps)
    _TIMES.move_to_end(key)

    while len(_TIMES) > _TIMES_LIMIT:
        _TIMES.popitem(last=False)

    return stamps


def timeframe_health(aligned, at_time, names=None):
    """
    Per-timeframe candle freshness for the backtest payload.

    Delegates to analysis.timeframe_health rather than keeping its own
    copy, so the live screen and the backtest report freshness the same
    way. Two definitions of "how old is this candle" would drift, and
    the backtest is the one that has to be defensible.
    """
    from analysis import timeframe_health as _health

    return _health(aligned, at_time, names=names)


# ============================================================
# THE ANALYSIS, BUILT THE WAY PRODUCTION BUILDS IT
# ============================================================

def build_analysis(candles_by_timeframe, at_time, canonical,
                   quote=None, timeframes=None):
    """
    The analysis dict analysis.analyse_instrument returns, built from
    historical candles.

    Same keys, same sources. Where the live version reads from
    fetcher.full_instrument, this reads from the alignment above.
    """
    if timeframes is None:
        timeframes = config.SCAN_TIMEFRAMES

    aligned = align(candles_by_timeframe, at_time)

    per_timeframe = {}

    for name in timeframes:
        per_timeframe[name] = analyse_timeframe(
            aligned.get(name, []), name
        )

    combined = combine_timeframes(per_timeframe)

    setup_tf = config.TF_ROLES.get("setup", "M15")

    setup_candles = aligned.get(setup_tf) or []

    spec = config.INSTRUMENTS.get(canonical) or {}

    from analysis import levels as level_module
    from learning import regime as regime_module
    from analysis import structure as structure_module

    key_levels = level_module.compute_levels(
        aligned, setup_tf,
        pip_size=(spec.get("pip") or 0.0001),
        # Levels must be measured from the price the decision is being
        # made at. In a backtest that is the newest close and the two
        # coincide; live, price has moved since the last M15 closed and
        # anchoring to the close put the gate's reference point a
        # quarter of an ATR behind the market.
        reference_price=(quote or {}).get("mid"),
    )

    market_regime = regime_module.detect_regime(setup_candles)

    return {
        "canonical": canonical,
        "label": spec.get("label", canonical),
        "group": spec.get("group"),
        # The backtest is not lying about where its data came from.
        "provider": "backtest",
        "provider_label": "historical candles",
        "realtime": False,
        "broker_symbol": canonical,
        "spec": {
            "digits": spec.get("digits"),
            "pip": spec.get("pip"),
            "pip_value": spec.get("pip_value"),
            "contract": spec.get("contract"),
            "spread_pips": spec.get("spread_pips"),
        },
        "available_timeframes": list(aligned.keys()),
        "overall": combined,
        "timeframes": per_timeframe,
        # Per-timeframe candle freshness, so a reader can tell a
        # current read from one that has been sitting for days. The
        # analysis never refuses on this - it reports, and the reader
        # decides - because what counts as too old is a risk setting,
        # not a measurement one.
        "timeframe_health": timeframe_health(
            aligned, at_time, names=list(per_timeframe)
        ),
        "quote": quote or {},
        "key_levels": key_levels,
        "regime": market_regime,
        "structure": structure_module.read_structure(
            aligned.get("H1") or setup_candles
        ),
        "timestamp": at_time,
    }


# ============================================================
# THE DECISION - PRODUCTION'S OWN FUNCTIONS, IN PRODUCTION ORDER
# ============================================================

def same_direction_cooldown(canonical, direction, open_positions,
                            when=None, max_open=None):
    """
    Cap how many same-direction trades may be open at once.

    `max_open` overrides SAME_DIRECTION_MAX_OPEN. The explorer passes 4
    instead of the shipped 2. The shipped constant is never modified.

    Now a CONCURRENCY CAP, not a wait. It used to hold a position shut
    until the previous same-direction trade closed or 60 minutes
    passed, which permitted exactly one position at a time and made
    MAX_OPEN_POSITIONS = 6 unreachable on a single instrument. It now
    allows up to SAME_DIRECTION_MAX_OPEN (2) and refuses the next.

    Why a cap rather than nothing: the original incident was four
    SELLs inside four minutes, entries 0.32 apart, sharing one stop.
    Six positions on one instrument in one direction is one bet at six
    times the intended risk. Two keeps room to add to a winner while
    capping the damage at about twice one trade.

    Why not rely on MAX_OPEN_POSITIONS alone: it counts positions and
    cannot see that six of them are the same trade. It waved the flood
    through by design.

    The OPPOSITE direction is never blocked here. A reversal is a
    different position, and stopping it would leave the account unable
    to respond to the move that made the first trade wrong.

    `when` is accepted and ignored. It stays in the signature so
    callers need no change and a future time-based rule needs no new
    argument at every call site.
    """
    result = {
        "pass": True,
        "reason": None,
        "checked": True,
        "blocked_by_ticket": None,
        "minutes_remaining": 0,
        # None, not config.SAME_DIRECTION_COOLDOWN_MINUTES.
        #
        # This field used to report 60 while the gate had no time rule
        # at all, which made a count-based cap look like a waiting
        # period to every consumer that read it. A field that lies
        # about why a trade was refused is worse than no field: it
        # sends whoever is reading it looking for a clock instead of a
        # count. The key stays so nothing downstream raises KeyError.
        "cooldown_minutes": None,
        "open_same_direction": 0,
    }

    # The explorer passes max_open=4. The shipped constant is read, not
    # modified, so nothing about the default behaviour changes.
    limit = max_open if max_open else getattr(
        config, "SAME_DIRECTION_MAX_OPEN", 2)

    result["same_direction_limit"] = limit

    if not limit or limit <= 0:
        result["reason"] = "Disabled."
        return result

    same = [
        p for p in (open_positions or [])
        if getattr(p, "canonical", None) == canonical
        and (getattr(p, "direction", "") or "").upper() == direction
    ]

    result["open_same_direction"] = len(same)

    if not same:
        return result

    # A CONCURRENCY CAP, not a wait. One same-direction position is
    # open, so this second one is allowed - it was previously refused
    # until the first closed or an hour passed, which made
    # MAX_OPEN_POSITIONS unreachable on a single instrument.
    if len(same) < limit:
        return result

    # Only now, with the cap already reached, is it refused.
    blocked_by = same[0]

    result["pass"] = False
    result["blocked_by_ticket"] = getattr(blocked_by, "ticket", None)
    result["minutes_remaining"] = 0

    result["reason"] = (
        f"{len(same)} {direction} trades on {canonical} are already open"
        + (f" (tickets "
           f"{', '.join(str(getattr(p, 'ticket', '?')) for p in same)})"
           if same else "")
        + f" and the limit for one direction is {limit}. Opening "
        f"another {direction} would stack the same bet beyond that. "
        f"Wait for one to close, or let the opposite direction open."
    )

    return result


def decide(analysis, canonical, score_threshold=None,
           balance=10000.0, quote=None, when=None,
           open_positions=None, data_source="LIVE"):
    """
    Apply the production entry gates to a built analysis.

    A THIN WRAPPER. The gates live in core/decision.py and are
    implemented exactly once. This function exists to keep the return
    shape every existing caller already depends on - eight of them,
    including the simulator and test_parity - and adds no logic of its
    own.

    Why it is still here
    --------------------
    Until 2026-10-13 this function contained a second, separate copy of
    every gate. It and core/signals.build_signal_plan() drifted: the
    live bot ran a basket cooldown this path did not, this path ran a
    same-direction cap the live bot did not, and the Phase 2 regime
    gate and quality checklist were added here first and therefore did
    nothing in production for two steps.

    That divergence is what makes a walk-forward worthless, and nothing
    in the system was going to notice it on its own. So the gates were
    extracted, and core/parity_assert.py now runs twelve fixtures
    through both paths at boot and refuses to start if they disagree.

    `when` is still the instant the decision is made FOR, and it is not
    a convenience parameter. run_all_filters() defaults it to now,
    which is right in production and wrong in a backtest: leaving it
    unset asked the session filter whether the market was open NOW,
    which refused 418 of 493 historical bars on a closed weekend and
    silently measured only whichever hours happened to be open on the
    day it ran.
    """
    verdict = evaluate_signal(
        analysis=analysis,
        canonical=canonical,
        quote=quote,
        when=when,
        open_positions=open_positions,
        score_threshold=score_threshold,
        balance=balance,
        data_source=data_source,
    )

    overall = (analysis or {}).get("overall") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = ((analysis or {}).get("timeframes") or {}).get(setup_tf) or {}

    # Everything the simulator and the diagnostics read, mapped onto the
    # shape they already expect. Nothing here decides anything.
    out = dict(verdict)

    out["bias"] = overall.get("bias", "NEUTRAL")
    out["agreement"] = overall.get("agreement", "NONE")
    out["decision"] = "SIGNAL" if verdict.get("ok") else "WAIT"
    out["quality_score"] = verdict.get("quality_score")
    out["quality_maximum"] = verdict.get("quality_maximum")
    out["score_threshold"] = verdict.get("score_threshold")
    out["score_gate_active"] = verdict.get("score_gate_active")
    out["score_note"] = verdict.get("score_note")
    out["mid"] = verdict.get("entry")
    out["patterns"] = [
        p.get("name") for p in (setup.get("patterns") or [])
        if isinstance(p, dict)
    ][:6]

    return out
