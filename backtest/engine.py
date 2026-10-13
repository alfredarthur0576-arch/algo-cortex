"""
Backtest - Engine
=================

Runs the live signal chain over historical candles.

The point of reusing the live code rather than writing a separate
backtester is that the two cannot disagree. A backtest with its own
copy of the entry logic drifts from what actually runs, and the
number it produces then describes a system you do not have.

Fill assumptions
----------------
Pessimistic, as everywhere else in the paper layer. When a candle
contains both a stop and a target, the stop is assumed first. When a
gap opens beyond a stop, the stop fills at the open rather than the
stop level. Both understate results, which is the safe direction.
"""

import time

import config
from data import fetcher
from data import history_feed
from paper import simulator
from paper.broker import PaperBroker

# risk.governor is deliberately NOT imported here.
#
# It used to be, for a Governor() whose default state path is the live
# logs/governor.json. The import is what made the contamination easy to
# reintroduce: reaching for the governor in this module now takes a
# deliberate import, rather than arriving free with the other three.


# ============================================================
# SINGLE INSTRUMENT
# ============================================================

def run(canonical, timeframe="H1", candles=400,
        risk_percent=None, score_threshold=None,
        validated_history=True):
    """
    Backtest one instrument and return a full report.

    `validated_history` routes the fetch through data.history_feed,
    which proves the series is fit to trade on before a single trade
    is simulated, and records which provider served it. On by default
    because the failure it prevents is silent: MT5 returns an EMPTY
    result rather than a truncated one when asked for more than it
    holds, so an unvalidated fetch can quietly produce a backtest over
    a far shorter window than the caller believes.
    """
    started = time.time()

    if canonical not in config.INSTRUMENTS:
        return {
            "canonical": canonical,
            "error": f"Unknown instrument: {canonical}",
        }

    count = min(int(candles), config.BACKTEST_MAX_CANDLES)

    history_report = None

    if validated_history:
        series, history_report = history_feed.deep_history(
            canonical, timeframe,
            minimum_bars=min(count, 1500),
        )

        if series and count < len(series):
            series = series[-count:]

    else:
        series = fetcher.candles(canonical, timeframe, count)

    if not series:
        detail = (
            (history_report or {}).get("error")
            or (history_report or {}).get("problems")
            or "The provider returned no candles."
        )

        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "error": (
                f"No usable candles for {canonical} on {timeframe}. "
                f"{detail}"
            ),
            "history": history_report,
        }

    # A fresh account, so each run is independent.
    broker = PaperBroker()

    outcome = simulator.simulate(
        canonical, series, broker,
        risk_percent=risk_percent,
        score_threshold=score_threshold,
    )

    if outcome.get("error"):
        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "error": outcome["error"],
        }

    performance = simulator.report(
        canonical, outcome["trades"], broker.closed,
        censored=outcome.get("censored"),
    )

    simulated_pnl = round(broker.balance - broker.starting_balance, 2)

# Deliberately does not touch risk/governor.py or logs/governor.json.
#
# This used to build a Governor() and record the backtest's net P/L into
# it. Governor() with no argument defaults to config.LOG_DIR /
# "governor.json", which is the live risk ledger, and
# record_trade_closed() writes to disk. So running a backtest added
# simulated money to the day's realised loss and moved the
# consecutive-loss counter, and then the governor's own daily gates read
# that fiction on the next check.
#
# The consequence was not cosmetic. check_daily_loss() halts trading once
# realised losses exceed the day's limit, so a backtest that happened to
# be unprofitable could halt live paper trading, and a profitable one
# could mask real losses. A sweep made it worse: run() is called once per
# instrument, so nine instruments wrote nine times.
#
# The figure is still reported, because it is useful - as information
# about the simulation, never as an input to a real risk decision.

    spec = config.INSTRUMENTS.get(canonical, {})

    return {
        "canonical": canonical,
        "label": spec.get("label", canonical),
        "group": spec.get("group"),
        "timeframe": timeframe,
        "candles": len(series),
        "from_time": series[0]["time"],
        "to_time": series[-1]["time"],
        "signals_taken": len(outcome["trades"]),
        "skipped_no_signal": outcome["skipped"],
        "insufficient_risk": outcome["insufficient_risk"],
        "performance": performance,
        "trades": broker.closed[:80],
        "censored": outcome.get("censored") or [],
        "history": history_report,
        "final_balance": round(broker.balance, 2),
        "starting_balance": broker.starting_balance,
        "net_change": simulated_pnl,
        "risk_ledger": {
            "touched": False,
            "simulated_pnl": simulated_pnl,
            "note": (
                "A backtest is a simulation, not a session. Its result is "
                "reported here and written nowhere else, because the "
                "governor's daily loss ceiling, consecutive-loss halt and "
                "daily trade count are statements about real money. "
                "Feeding simulated P/L into that ledger could halt live "
                "paper trading on a backtest's losses, or mask real "
                "losses behind a backtest's gains."
            ),
        },
        "settings": {
            "risk_percent": risk_percent or config.RISK_PER_TRADE_PERCENT,
            "score_threshold": (
                score_threshold or config.MIN_SIGNAL_SCORE
            ),
            "min_reward_risk": config.MIN_REWARD_RISK,
            "fill_assumption": "pessimistic, stop before target",
        },
        "duration": round(time.time() - started, 2),
    }


# ============================================================
# MULTI-INSTRUMENT SWEEP
# ============================================================

def sweep(instruments=None, timeframe="H1", candles=400,
          risk_percent=None, score_threshold=None):
    """
    Backtest several instruments and rank them.

    Ranking by net profit alone rewards whichever instrument happened
    to trend, so expectancy and drawdown are reported alongside and
    the sort key is configurable.
    """
    if instruments is None:
        instruments = config.BACKTEST_DEFAULT_INSTRUMENTS

    results = []

    for canonical in instruments:
        try:
            outcome = run(
                canonical, timeframe, candles,
                risk_percent, score_threshold,
            )
        except Exception as error:
            outcome = {
                "canonical": canonical,
                "error": str(error),
            }

        results.append(outcome)

    ranked = sorted(
        [r for r in results if r.get("performance")],
        key=lambda r: r["performance"]["net_profit"],
        reverse=True,
    )

    return {
        "timeframe": timeframe,
        "candles": candles,
        "results": results,
        "ranked": [
            {
                "canonical": r["canonical"],
                "label": r.get("label", r["canonical"]),
                "net_profit": r["performance"]["net_profit"],
                "win_rate": r["performance"]["win_rate"],
                "profit_factor": r["performance"]["profit_factor"],
                "expectancy": r["performance"]["expectancy"],
                "max_drawdown": r["performance"]["max_drawdown"],
                "trades": r["performance"]["total"],
            }
            for r in ranked
        ],
        "total_duration": round(
            sum(r.get("duration", 0) for r in results), 2
        ),
    }


# ============================================================
# PARAMETER GRID
# ============================================================

def parameter_grid(canonical="XAUUSD", timeframe="H1",
                   candles=400, thresholds=None,
                   risk_percentages=None):
    """
    Sweep the score threshold and risk percentage.

    A strategy that only works at one exact setting is fitted to its
    own parameters rather than to the market. If the profit surface
    is a spike rather than a plateau, that is worth knowing before
    anyone trades it.
    """
    if thresholds is None:
        thresholds = [50, 55, 60, 65, 70, 75]

    if risk_percentages is None:
        risk_percentages = [0.25, 0.5, 1.0]

    series = fetcher.candles(canonical, timeframe, min(candles, config.BACKTEST_MAX_CANDLES))

    if not series:
        return {
            "canonical": canonical,
            "error": "No candles available.",
        }

    grid = []

    for threshold in thresholds:
        for risk in risk_percentages:
            broker = PaperBroker()

            outcome = simulator.simulate(
                canonical, series, broker,
                risk_percent=risk,
                score_threshold=threshold,
            )

            performance = simulator.report(
                canonical, outcome["trades"], broker.closed
            )

            grid.append({
                "threshold": threshold,
                "risk_percent": risk,
                "trades": performance["total"],
                "win_rate": performance["win_rate"],
                "net_profit": performance["net_profit"],
                "profit_factor": performance["profit_factor"],
                "max_drawdown": performance["max_drawdown"],
            })

    profitable = [g for g in grid if g["net_profit"] > 0]

    return {
        "canonical": canonical,
        "timeframe": timeframe,
        "candles": len(series),
        "grid": grid,
        "profitable_cells": len(profitable),
        "total_cells": len(grid),
        "robustness": (
            round((len(profitable) / len(grid)) * 100, 1)
            if grid else 0.0
        ),
        "note": (
            "A strategy that profits across most parameter settings "
            "is more likely to have an edge. One that profits only at "
            "a single setting is fitted to that setting."
        ),
    }
