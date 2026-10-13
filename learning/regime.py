"""
Learning - Market Regime
========================

Decides whether a market is trending or ranging, and scales
conviction accordingly.

Why this matters
----------------
A single rule set applied to both conditions is a compromise that
suits neither. Breakout and pullback entries work in a trend and
lose consistently in a range. Scalping reversals work in a range
and get run over in a trend.

This scales conviction rather than filtering. A filter that blocks
every trade in a ranging market leaves the bot with nothing to do,
and a bot that never trades cannot learn from anything. Reducing
conviction keeps it active while making it more careful.

Two inputs
----------
ADX for direction strength, and efficiency ratio for how much of the
recent range actually converted into movement.

The efficiency ratio is the part that matters. ADX alone is fooled by
a slow drift: a market creeping sideways at a consistent rate looks
trending on ADX while going nowhere. Efficiency catches that, because
a drift consumes most of its range in one direction. Real
breakout behaviour leaves much of the range untouched.

ADX also says nothing about direction on its own. A high ADX in a
downtrend is a strong downtrend, not a buy signal, so direction comes
from the moving averages and ADX only contributes strength.
"""

import math

# ============================================================
# REGIME
# ============================================================

def detect_regime(candles):
    """
    Is this market trending or ranging?

    A single strategy applied to both conditions is a compromise
    that suits neither. Trending markets reward breakouts and
    pullback entries; ranging markets punish both.

    Uses ADX for direction strength plus the ratio of the recent
    range to the longer range, because a high ADX during a downtrend
    is a strong downtrend, not a buy signal.
    """
    if not candles or len(candles) < 60:
        return {
            "regime": "UNKNOWN",
            "confidence": 0.0,
            "detail": "Not enough history.",
        }

    import indicators

    snapshot = indicators.snapshot(candles)

    adx_value = (snapshot.get("adx") or {}).get("adx") or 0.0
    ma_trend = (snapshot.get("sma") or {}).get("trend", "NEUTRAL")

    # Direction from the moving averages.
    direction = (
        "UP" if ma_trend == "BULLISH"
        else "DOWN" if ma_trend == "BEARISH"
        else "FLAT"
    )

    # How much of the recent move sits inside the recent range. Low
    # values mean price is going somewhere; high values mean it is
    # going nowhere in particular.
    recent = candles[-20:]
    recent_range = max(c["high"] for c in recent) - min(
        c["low"] for c in recent
    )
    recent_move = abs(recent[-1]["close"] - recent[0]["close"])

    efficiency = recent_move / recent_range if recent_range > 0 else 0

    # Efficiency is the deciding input, not ADX.
    #
    # ADX is fooled by slow drift: a market creeping sideways at a
    # consistent rate scores high on ADX while going nowhere, which
    # is exactly the case where breakout logic fails. Efficiency
    # catches it, because drift consumes only a fraction of its
    # range in one direction while a genuine breakout converts most
    # of it.
    #
    # So: low efficiency means ranging regardless of ADX. High
    # efficiency plus strong ADX means trending. High efficiency
    # alone is not enough, because a fast range can convert a lot
    # of its own range.
    if efficiency < 0.30:
        regime = "RANGING"
        confidence = min(1.0, 0.5 + (0.30 - efficiency) / 0.30)
        detail = (
            f"Only {efficiency:.0%} of the recent range converted to "
            f"direction. Price is going sideways"
            + (
                f", despite ADX reading {adx_value:.0f}."
                if adx_value >= 25
                else "."
            )
        )

    elif adx_value >= 25 and efficiency >= 0.45:
        regime = f"TRENDING_{direction}"
        confidence = min(1.0, (adx_value - 25) / 25 + 0.3)
        detail = (
            f"ADX {adx_value:.0f} and {efficiency:.0%} of the range "
            f"converted to direction."
        )

    elif efficiency < 0.45:
        regime = "RANGING"
        confidence = 0.4
        detail = (
            f"{efficiency:.0%} efficiency is too low to call a trend. "
            "Treating this as a range."
        )

    else:
        regime = "TRANSITIONAL"
        confidence = 0.3
        detail = (
            f"ADX {adx_value:.0f} with {efficiency:.0%} efficiency. "
            "Efficient but not strongly directional."
        )

    return {
        "regime": regime,
        "confidence": round(confidence, 2),
        "direction": direction,
        "adx": round(adx_value, 1),
        "efficiency": round(efficiency, 3),
        "detail": detail,
    }


def regime_bias(regime_info):
    """
    How much a signal should be trusted in this regime.

    Not a filter. A filter that blocks everything in a ranging
    market leaves the bot with nothing to do, and a bot that never
    trades cannot learn. This scales conviction instead.
    """
    regime = (regime_info or {}).get("regime", "UNKNOWN")

    return {
        "TRENDING_UP": 1.10,
        "TRENDING_DOWN": 1.10,
        "RANGING": 0.80,
        "TRANSITIONAL": 0.90,
        "UNKNOWN": 1.0,
    }.get(regime, 1.0)
