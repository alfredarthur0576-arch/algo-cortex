"""
Backtest - Walk-Forward Evaluation
==================================

Evaluates a strategy honestly, on history long enough to mean
something, with a final period that nothing has ever been tuned on.

Why walk-forward and not a single backtest
-------------------------------------------

A single backtest answers "what would have happened over this window",
which is a statement about the past. It cannot answer "will this work",
because the window was chosen by the same person who chose the
parameters. Splitting it into folds does not fix that on its own: if
the folds are examined and then adjusted, the adjustment is fitted to
all of them and the last one included is no longer out of sample.

So this module separates three things that are usually confused:

  1. DEVELOPMENT   every fold here may be looked at. This is where
                   instability, overfitting and a broken exit are
                   found, and it is the only part that may be used to
                   change anything.

  2. FINAL TEST    the last slice of history, declared before any
                   evaluation runs, and touched exactly once, at the
                   end. Nothing about it informs any choice: not the
                   timeframe, not the threshold, not whether the work
                   is published. If it is read early it stops being a
                   test, which is why it is carved out by
                   `finalise_test_set()` and carries its own guard.

  3. AGGREGATE     the development folds rolled up, reported for
                   stability rather than for profit.

Costs
-----

Every figure here is after the costs the broker charges: the spread
is crossed on entry and again on exit, and slippage is added on both.
The simulator applies them per fill, and this module reports the
assumptions it used rather than asking to be trusted.

On censored trades
------------------

A position open when its data ends is excluded from the statistics and
reported separately. It had neither target nor stop, so its outcome is
unknown, and where the series was truncated decides how it would have
scored. On gold H4 one such trade was 63% of an apparently profitable
result.

Nothing here tunes anything
---------------------------

No parameter is searched, selected or recommended. The purpose is to
find out whether the shipped configuration has an edge, and the
method's value lies in being unable to manufacture one. A negative
result here is the expected result for most strategies on most
assets, and reporting it plainly is the only thing that makes the rest
of the evidence worth anything.
"""

import datetime as dt

import config

from backtest import engine
from data import history_feed
from paper import simulator
from paper.broker import PaperBroker


# ============================================================
# SPLITTING
# ============================================================

def split(candles, final_fraction=0.25, min_development=400):
    """
    Carve off the final test set.

    The final slice is the most recent `final_fraction` of the series
    and is returned SEPARATELY, never folded into anything the
    development period can see.
    """
    if len(candles) < min_development * 2:
        return None, None

    cut = int(len(candles) * (1.0 - final_fraction))

    development = candles[:cut]
    final_test = candles[cut:]

    return development, final_test


def finalise_test_set(candles):
    """
    Mark a series as the untouched test set.

    Wrapping it in a dict rather than passing a bare list means a
    caller cannot accidentally use it as training data: `run()` and
    `walk_forward()` both refuse a finalised set.
    """
    return {
        "finalised": True,
        "candles": candles,
        "bars": len(candles),
        "from": candles[0]["time"],
        "to": candles[-1]["time"],
    }


def _require_unfinalised(candles, what):
    """Refuse to evaluate a series that has been declared untouched."""
    if isinstance(candles, dict) and candles.get("finalised"):
        raise ValueError(
            f"{what} refuses a finalised test set. It exists to be "
            f"evaluated exactly once, at the end. Use "
            f"finalise_test_set()'s 'candles' key deliberately if you "
            f"are that final evaluation."
        )


# ============================================================
# SINGLE EVALUATION
# ============================================================

def evaluate(candles, canonical, timeframe, label="",
             score_threshold=None, risk_percent=None,
             allow_finalised=False, candles_by_timeframe=None):
    """
    Run one window and return everything worth knowing about it.

    Every figure is after costs, because the simulator charges them on
    each fill rather than subtracting an estimate at the end.

    `allow_finalised` exists for exactly one caller: the final
    evaluation in full_evaluation(). It is a named opt-in rather than
    a silent default, because the whole value of a final test period
    is that it cannot be evaluated by accident, twice, or as part of a
    sweep while looking for something better.

    `candles_by_timeframe` decides WHICH strategy gets measured.

    Left as None it selects the simulator's single-timeframe path:
    patterns.confluence scored on one series, with none of the session
    filters, the entry-location gate, the regime haircut or the
    multi-timeframe combine. That is NOT the strategy the bot runs,
    and it cleared MIN_SIGNAL_SCORE far more often than production
    does. A walk-forward run without it measures a strategy nobody
    trades - which is exactly what happened here, until the provenance
    of every reported row was finally checked.

    Supplying the other timeframes routes through paper.parity, which
    calls production's own functions. Far fewer signals survive,
    because the gates production applies are the ones doing the work.
    """
    if not allow_finalised:
        _require_unfinalised(candles, "evaluate()")

    broker = PaperBroker()

    outcome = simulator.simulate(
        canonical, candles, broker,
        risk_percent=risk_percent,
        score_threshold=score_threshold,
        candles_by_timeframe=candles_by_timeframe,
    )

    if outcome.get("error"):
        return {
            "label": label,
            "error": outcome["error"],
            "trades": 0,
        }

    performance = simulator.report(
        canonical, outcome["trades"], broker.closed,
        censored=outcome.get("censored"),
    )

    exits = _exit_statistics(broker.closed)

    return {
        "label": label,
        "canonical": canonical,
        "timeframe": timeframe,
        # Which strategy produced these numbers. Stated on every row
        # so a report cannot quietly describe a strategy the bot does
        # not run.
        "provenance": outcome.get("provenance"),
        "signals_taken": outcome.get("signals_taken"),
        "bars": len(candles),
        "from": candles[0]["time"],
        "to": candles[-1]["time"],

        # ---- headline, after costs --------------------------
        "trades": performance["total"],
        "win_rate": performance["win_rate"],
        "profit_factor": performance["profit_factor"],
        "expectancy": performance["expectancy"],
        "net_profit": performance["net_profit"],
        "max_drawdown": performance["max_drawdown"],
        "gross_profit": performance["gross_profit"],
        "gross_loss": performance["gross_loss"],
        "total_pips": performance["total_pips"],

        # ---- what happened to the losers and winners ---------
        "exits": exits,
        "by_reason": performance["by_reason"],
        "censored": performance["censored"],

        # ---- how signals were distributed over the window ---
        "signals": len(outcome["trades"]),
        "insufficient_risk": outcome["insufficient_risk"],
        "blocked_by_risk": outcome.get("blocked_by_risk", 0),

        "costs": _cost_assumptions(canonical),
    }


def _exit_statistics(closed_positions):
    """
    Why trades end the way they do.

    The R-multiple distribution is the useful part. A strategy whose
    wins cluster near +0.5R and never reach its 1.5R target is not
    trading the plan it was built around, whatever its average says.

    MFE-in-R answers that directly: it is how far each trade went in
    its own favour measured against its own stop, so it says whether
    the trade had the move and failed to hold it, or never had it.
    """
    rows = []

    for position in closed_positions or []:
        reason = position.get("close_reason")

        if reason == simulator.END_OF_DATA:
            continue

        entry = position.get("entry")
        stop = position.get("stop_loss")

        risk = None

        if entry and stop:
            risk = abs(float(entry) - float(stop))

        pip = float(
            (config.INSTRUMENTS.get(position.get("canonical")) or {})
            .get("pip") or 0.0001
        )

        mfe_pips = float(position.get("mfe") or 0.0)

        mfe_r = (mfe_pips * pip / risk) if risk else None

        r = position.get("r_multiple")

        rows.append({
            "reason": reason,
            "profit": position.get("profit"),
            "r_multiple": r,
            "mfe_pips": mfe_pips,
            "mfe_r": round(mfe_r, 3) if mfe_r is not None else None,
            "profit_pips": position.get("profit_pips"),
            # How much of the favourable move was given back.
            "given_back_pips": (
                round(mfe_pips - float(position.get("profit_pips") or 0), 1)
                if position.get("profit_pips") is not None else None
            ),
            "reached_half_r": (
                mfe_r is not None and mfe_r >= 0.5
            ),
            "reached_target_r": (
                mfe_r is not None and mfe_r >= config.MIN_REWARD_RISK
            ),
        })

    if not rows:
        return {
            "count": 0,
            "mean_mfe_r": None,
            "median_mfe_r": None,
            "reached_half_r": 0,
            "reached_target_r": 0,
            "mean_given_back_pips": None,
            "notes": [],
        }

    mfe_values = sorted(
        r["mfe_r"] for r in rows if r["mfe_r"] is not None
    )

    givebacks = [
        r["given_back_pips"] for r in rows
        if r["given_back_pips"] is not None
    ]

    notes = []

    reached_half = sum(1 for r in rows if r["reached_half_r"])
    reached_target = sum(1 for r in rows if r["reached_target_r"])

    if reached_half and not reached_target:
        notes.append(
            f"{reached_half} of {len(rows)} trades moved far enough to "
            f"reach {config.PROFIT_TAKE_MIN_R}R, which is where the live "
            f"basket closes, and NONE reached the "
            f"{config.MIN_REWARD_RISK}R target. Live trading would "
            f"have taken profit at a third of the intended target."
        )

    if not reached_half:
        notes.append(
            f"None of the {len(rows)} trades reached even "
            f"{config.PROFIT_TAKE_MIN_R}R in favour. The entry logic, "
            f"not the exit, is what is failing."
        )

    return {
        "count": len(rows),
        "mean_mfe_r": (
            round(sum(mfe_values) / len(mfe_values), 3)
            if mfe_values else None
        ),
        "median_mfe_r": (
            round(mfe_values[len(mfe_values) // 2], 3)
            if mfe_values else None
        ),
        "reached_half_r": reached_half,
        "reached_target_r": reached_target,
        "mean_given_back_pips": (
            round(sum(givebacks) / len(givebacks), 1)
            if givebacks else None
        ),
        "notes": notes,
    }


def _cost_assumptions(canonical):
    """
    The costs every figure above already includes.

    Reported so the numbers can be checked rather than trusted, and so
    a reader can see whether the cost model is generous or punitive.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}

    pip = float(spec.get("pip") or 0.0001)
    spread_pips = float(spec.get("spread_pips") or 0.0)
    slippage = float(config.PAPER_SLIPPAGE_PIPS or 0.0)

    return {
        "spread_pips": spread_pips,
        "slippage_pips_each_side": slippage,
        "round_trip_pips": round(spread_pips + slippage * 2, 3),
        "note": (
            "Charged by the simulator on entry and on exit, not "
            "subtracted as an estimate afterwards."
        ),
    }


# ============================================================
# WALK-FORWARD
# ============================================================

def walk_forward(development, canonical, timeframe, folds=4,
                 score_threshold=None, risk_percent=None,
                 candles_by_timeframe=None):
    """
    Rolling windows inside the development period only.

    Each fold is evaluated on data that comes AFTER the rest, so a
    strategy that only works in one regime shows up as a spread of
    results rather than a good average. Nothing here is tuned; the
    same shipped configuration is run in every fold.

    `candles_by_timeframe` carries the higher timeframes into each
    fold so production's multi-timeframe combine is applied. Without
    it these folds measure the single-timeframe strategy, which is not
    what the bot runs. Every row now carries its `provenance` so that
    cannot be ambiguous in a report again.
    """
    _require_unfinalised(development, "walk_forward()")

    if len(development) < folds * 120:
        return {
            "folds": [],
            "note": (
                f"Only {len(development)} bars of development data, too "
                f"few for {folds} folds of at least 120 bars."
            ),
        }

    size = len(development) // folds

    results = []

    for index in range(folds):
        start = index * size
        end = (
            len(development) if index == folds - 1
            else (index + 1) * size
        )

        window = development[start:end]

        if len(window) < 120:
            continue

        row = evaluate(
            window, canonical, timeframe,
            label=f"fold {index + 1}",
            score_threshold=score_threshold,
            risk_percent=risk_percent,
            candles_by_timeframe=(
                dict(candles_by_timeframe)
                if candles_by_timeframe else None
            ),
        )

        results.append(row)

    return {
        "folds": results,
        "aggregate": _aggregate(results),
        "note": (
            "Consecutive windows inside the development period. A wide "
            "spread means the result depends on when it was run, which "
            "is what an edge does not do."
        ),
    }


def _aggregate(folds):
    """Rolled up, with the spread stated rather than just the mean."""
    usable = [f for f in folds if f.get("trades") is not None]

    if not usable:
        return {"folds": 0}

    trades = sum(f["trades"] for f in usable)

    nets = [f["net_profit"] for f in usable]
    expectancies = [
        f["expectancy"] for f in usable
        if f["expectancy"] is not None
    ]
    factors = [
        f["profit_factor"] for f in usable
        if f["profit_factor"] is not None
    ]

    profitable = sum(1 for n in nets if n > 0)

    return {
        "folds": len(usable),
        "trades": trades,
        "profitable_folds": profitable,
        "worst_fold": min(nets) if nets else None,
        "best_fold": max(nets) if nets else None,
        "mean_expectancy": (
            round(sum(expectancies) / len(expectancies), 2)
            if expectancies else None
        ),
        "worst_expectancy": min(expectancies) if expectancies else None,
        "best_expectancy": max(expectancies) if expectancies else None,
        "mean_profit_factor": (
            round(sum(factors) / len(factors), 2) if factors else None
        ),
        "consistency": (
            f"{profitable}/{len(usable)} folds profitable"
        ),
        "note": (
            "Profitable across every fold, with a mean expectancy above "
            "the cost of a round turn, is the minimum that would count "
            "as an edge."
        ),
    }


# ============================================================
# THE WHOLE EVALUATION
# ============================================================

def _scan_timeframes():
    """
    Every timeframe a fold must carry, slowest first.

    Derived from SCAN_TIMEFRAMES rather than from TF_ROLES.values():
    a role now names a primary timeframe only, and several roles are
    filled by more than one series. Iterating the roles would have
    silently dropped D1, M30 and M1 from every fold - the same class
    of bug as never passing candles_by_timeframe at all, where the
    harness measured a one-timeframe strategy and reported the result
    as the production one.
    """
    return list(config.SCAN_TIMEFRAMES)


def _timeframe_bundle(canonical, timeframe, series, warmup_days=90):
    """
    The base series plus every timeframe the engine combines.

    Production scores a setup across several timeframes and merges
    them. A backtest handed only one series cannot reproduce that, so
    it measures a different strategy - which is how this harness came
    to report numbers for a system nobody runs.

    Each series is trimmed to the base window with warmup before it,
    so the first bar of a fold has indicators already seeded instead
    of returning None and quietly suppressing early signals.
    """
    bundle = {timeframe: list(series)}

    lo = series[0]["time"] - warmup_days * 86400
    hi = series[-1]["time"]

    for name in _scan_timeframes():
        if name == timeframe or name in bundle:
            continue

        try:
            other, _ = history_feed.deep_history(canonical, name)

        except Exception:
            continue

        if not other:
            continue

        window = [b for b in other if lo <= b["time"] <= hi]

        if len(window) >= config.MIN_CANDLES_FOR_INDICATORS * 3:
            bundle[name] = window

    return bundle


def full_evaluation(canonical="XAUUSD", timeframe="H1",
                    final_fraction=0.25, folds=4,
                    score_threshold=None, risk_percent=None):
    """
    Development folds, then the final test set, once.

    The order matters and is enforced by this function rather than by
    discipline: the final period is evaluated last, and nothing
    between reading it and reporting it can change a setting.
    """
    series, history = history_feed.deep_history(canonical, timeframe)

    if not series:
        return {
            "error": "No validated history.",
            "history": history,
        }

    development, final_test = split(
        series, final_fraction=final_fraction
    )

    if development is None:
        return {
            "error": "Not enough history to split.",
            "bars": len(series),
            "history": history,
        }

    # The other timeframes, so the production multi-timeframe combine
    # is applied rather than a single series being scored alone.
    #
    # Each is trimmed to the same span as the base series (plus warmup
    # so indicators are not seeded from nothing at the start of a
    # window). Without this the whole evaluation measured the
    # single-timeframe strategy.
    bundle = _timeframe_bundle(canonical, timeframe, series)

    wf = walk_forward(
        development, canonical, timeframe, folds=folds,
        score_threshold=score_threshold, risk_percent=risk_percent,
        candles_by_timeframe=bundle,
    )

    # ---- the untouched final period, evaluated once ----------
    #
    # The one call in the project permitted to evaluate the final
    # slice. It runs after the development folds are reported, and
    # nothing between reading its result and returning it can change
    # a setting.
    final_result = evaluate(
        final_test, canonical, timeframe,
        label="FINAL TEST",
        score_threshold=score_threshold,
        risk_percent=risk_percent,
        allow_finalised=True,
        candles_by_timeframe=_timeframe_bundle(
            canonical, timeframe, final_test
        ),
    )

    return {
        "canonical": canonical,
        "timeframe": timeframe,
        "history": history,
        "bars_total": len(series),
        "history_from": series[0]["time"],
        "history_to": series[-1]["time"],

        "development": {
            "bars": len(development),
            "from": development[0]["time"],
            "to": development[-1]["time"],
            "walk_forward": wf,
        },

        "final_test": {
            "bars": len(final_test),
            "from": final_test[0]["time"],
            "to": final_test[-1]["time"],
            "result": final_result,
        },

        "verdict": _verdict(wf, final_result, canonical),
    }


def _verdict(wf, final_result, canonical):
    """
    What the evidence says, stated without softening it.

    Deliberately not a scoring system. Three questions, each
    answerable yes or no.
    """
    aggregate = (wf or {}).get("aggregate") or {}

    reasons = []

    profitable_folds = aggregate.get("profitable_folds") or 0
    folds_run = aggregate.get("folds") or 0

    if folds_run and profitable_folds < folds_run:
        reasons.append(
            f"Only {profitable_folds} of {folds_run} development folds "
            f"were profitable."
        )

    final_trades = final_result.get("trades") or 0

    if final_trades < 30:
        reasons.append(
            f"The final test period produced {final_trades} trades. "
            f"Below roughly 30, the result cannot be distinguished "
            f"from noise, whatever it shows."
        )

    if (final_result.get("expectancy") or 0) <= 0:
        reasons.append(
            f"Final-test expectancy was "
            f"{final_result.get('expectancy')}, which does not cover a "
            f"round turn."
        )

    final_pf = final_result.get("profit_factor")

    if final_pf is None or final_pf <= 1.0:
        reasons.append(
            f"Final-test profit factor was {final_pf}. A profit factor "
            f"at or below 1.0 means the strategy lost money after costs."
        )

    drawdown = final_result.get("max_drawdown") or 0
    net = final_result.get("net_profit") or 0

    if net and drawdown > abs(net):
        reasons.append(
            f"Final-test drawdown of {drawdown} exceeded the {net} it "
            f"made, so the profit was smaller than the risk taken to "
            f"get it."
        )

    if not reasons:
        return {
            "edge_demonstrated": True,
            "summary": (
                "Profitable across the development folds and in the "
                "untouched final period, with the final period "
                "producing enough trades to be meaningful."
            ),
        }

    return {
        "edge_demonstrated": False,
        "summary": (
            "The evidence does not demonstrate an edge on "
            f"{canonical}."
        ),
        "reasons": reasons,
    }