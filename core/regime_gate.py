"""
Market regime gate
==================

Before any signal is evaluated, decide what KIND of market this is. A
setup means different things in different markets, and asking "is this
a good long?" without knowing whether the market is trending or
ranging is the question that produced a 4-trade run in which every
entry was the same direction into the same sideways tape.

Three regimes
-------------

    TRENDING_UP     price above the D1 AND H4 moving averages, and
                    efficiency above REGIME_EFFICIENCY_MIN. Longs only.

    TRENDING_DOWN   price below both, efficiency above the threshold.
                    Shorts only.

    RANGING         efficiency below the threshold. No directional
                    bias from this gate.

Why efficiency, not ADX
-----------------------

ADX is the obvious choice and it is the wrong one on this instrument.
Measured live on Exness XAUUSDz across every timeframe, ADX read 58-85
while the efficiency ratio read 2-13%. Gold was moving violently and
going nowhere, and ADX reported the violence as strength.

The project's own learning/regime.py says the same thing in its own
words: "ADX alone is fooled by a slow drift... Efficiency catches
that, because a drift consumes most of its range in one direction."

So this gate reads efficiency, and takes ADX nowhere near the decision.

Why D1 and H4
-------------

The rules below are defined against the daily and four-hour moving
averages, and until 2026-10-13 neither timeframe was being fetched.
The scan carried H1/M15/M5/M1, which meant a judgement about the
daily trend was being made from fifteen-minute candles. Both
timeframes are now in SCAN_TIMEFRAMES.

RANGING and boundaries
----------------------

A range is not "trade anything". In a range the only sensible buys are
at support and the only sensible shorts are at resistance - and that
rule already exists, as the AT_SUPPORT and AT_RESISTANCE checks in
risk/entry.py. This gate does not duplicate them. It reports the regime
and, for a range, points at those two checks as the thing that decides
whether an entry is allowed.

Doing it twice would mean two gates reading different definitions of
"near a level", and the more permissive one would decide.
"""

import config


def _ema(closes, period):
    """Exponential moving average, or None if there is not enough."""
    if not closes or len(closes) < period:
        return None

    k = 2.0 / (period + 1)
    value = sum(closes[:period]) / period

    for price in closes[period:]:
        value = price * k + value * (1 - k)

    return value


def _ema_from(timeframe_data, which="slow_ema"):
    """
    Pull a moving average out of the analysis.

    The project's indicator block has no top-level "ema" key. The EMAs
    are nested inside `indicators.sma` as `fast_ema` and `slow_ema`,
    alongside a ready-made `trend` string. A first attempt looked for
    indicators.ema_50 and found nothing, so the gate classified every
    market UNKNOWN and quietly did nothing - which is the failure mode
    that looks most like a working gate, because it never refuses.

    `slow_ema` is the default. The fast EMA reacts within a few bars and
    is closer to current price by construction; asking whether price is
    above the fast EMA is very nearly asking whether it went up
    recently, which is not the question a regime gate exists to answer.
    """
    if not isinstance(timeframe_data, dict):
        return None

    indicators = timeframe_data.get("indicators") or {}

    # Nested, where they actually live.
    sma = indicators.get("sma")
    if isinstance(sma, dict):
        value = sma.get(which)
        if isinstance(value, (int, float)):
            return float(value)

    # A flat dict, if a caller passes one.
    for key in (which, "ema_50", "ema50", "ema"):
        value = indicators.get(key)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict):
            for candidate in value.values():
                if isinstance(candidate, (int, float)):
                    return float(candidate)

    return None


def _closes(timeframe_data):
    if not isinstance(timeframe_data, dict):
        return None
    closes = timeframe_data.get("closes")
    if isinstance(closes, list) and closes:
        try:
            return [float(c) for c in closes]
        except (TypeError, ValueError):
            return None
    return None


def classify(analysis, mid=None):
    """
    What kind of market is this?

    Returns a dict carrying the verdict and the evidence behind it. The
    evidence matters more than the verdict: a regime call with no
    numbers attached is indistinguishable from a guess, and this gate
    can refuse a trade.

    The price argument is named `mid` to match entry_location.check(),
    which this gate sits beside in parity.decide(). Two neighbours in
    the same function taking the same concept under different names is
    a trap for whoever wires the next one.
    """
    timeframes = (analysis or {}).get("timeframes") or {}

    d1 = timeframes.get("D1") or {}
    h4 = timeframes.get("H4") or {}
    h1 = timeframes.get("H1") or {}

    # Price: prefer the live quote, fall back to the setup timeframe.
    if mid is None:
        mid = d1.get("close") or h4.get("close") or h1.get("close")

    d1_ema = _ema_from(d1, "slow_ema")
    h4_ema = _ema_from(h4, "slow_ema")

    # Efficiency from the project's own regime detector when present.
    regime_block = (analysis or {}).get("regime") or {}
    efficiency = None
    if isinstance(regime_block, dict):
        raw = regime_block.get("efficiency")
        if isinstance(raw, (int, float)):
            efficiency = float(raw)

    if efficiency is None:
        # Fall back to the measure this module can compute itself:
        # how much of the recent H1 range converted into direction.
        closes = _closes(h1)
        if closes and len(closes) >= 60:
            window = closes[-60:]
            span = max(window) - min(window)
            if span > 0:
                fast = _ema(window[-40:], 20)
                slow = _ema(window, 50)
                if fast is not None and slow is not None:
                    efficiency = abs(fast - slow) / span

    threshold = float(getattr(config, "REGIME_EFFICIENCY_MIN", 0.30))

    result = {
        "regime": "UNKNOWN",
        "direction": None,
        "efficiency": round(efficiency, 3) if efficiency is not None else None,
        "efficiency_min": threshold,
        "d1_ema50": round(d1_ema, 3) if d1_ema else None,
        "h4_ema50": round(h4_ema, 3) if h4_ema else None,
        "price": mid,
        "reason": "",
        "check": {},
    }

    # ---- not enough evidence to call it anything ---------------
    if mid is None or efficiency is None or d1_ema is None or h4_ema is None:
        missing = []
        if mid is None:
            missing.append("price")
        if efficiency is None:
            missing.append("efficiency")
        if d1_ema is None:
            missing.append("D1 EMA")
        if h4_ema is None:
            missing.append("H4 EMA")

        result["regime"] = "UNKNOWN"
        result["reason"] = (
            "Not enough higher-timeframe data to classify the market: "
            "no %s. Refusing to guess." % ", ".join(missing)
        )
        return result

    above = mid > d1_ema and mid > h4_ema
    below = mid < d1_ema and mid < h4_ema

    if efficiency < threshold:
        result["regime"] = "RANGING"
        result["reason"] = (
            "Efficiency %.0f%% is below the %.0f%% trend threshold. This "
            "is a range: no directional bias from the regime gate. "
            "Entries are still limited to range boundaries by "
            "AT_SUPPORT and AT_RESISTANCE."
            % (efficiency * 100, threshold * 100)
        )
        return result

    if above:
        result["regime"] = "TRENDING_UP"
        result["direction"] = "BUY"
        result["reason"] = (
            "Price %.2f is above both the D1 EMA (%.2f) and the H4 EMA "
            "(%.2f), with %.0f%% efficiency. Trending up: only BUY setups "
            "are considered."
            % (mid, d1_ema, h4_ema, efficiency * 100)
        )
        return result

    if below:
        result["regime"] = "TRENDING_DOWN"
        result["direction"] = "SELL"
        result["reason"] = (
            "Price %.2f is below both the D1 EMA (%.2f) and the H4 EMA "
            "(%.2f), with %.0f%% efficiency. Trending down: only SELL "
            "setups are considered."
            % (mid, d1_ema, h4_ema, efficiency * 100)
        )
        return result

    # Above one and below the other, or between them.
    result["regime"] = "RANGING"
    result["reason"] = (
        "Price %.2f sits between the D1 EMA (%.2f) and the H4 EMA "
        "(%.2f). Higher timeframes disagree, so no direction is taken "
        "despite %.0f%% efficiency."
        % (mid, d1_ema, h4_ema, efficiency * 100)
    )
    return result


def check(analysis, direction, mid=None):
    """
    Gate one direction against the regime.

    Returns a verdict in the same shape as the other entry gates, so a
    refusal reads the same way on the dashboard as a refused spread or
    a refused reward-to-risk.
    """
    verdict = classify(analysis, mid)

    check = {
        "name": "Market regime",
        "pass": True,
        "reason": verdict["reason"],
        "value": verdict["regime"],
        "limit": verdict["efficiency_min"],
    }

    # UNKNOWN does not block. It is missing data, not a market state,
    # and refusing every trade while a candle is still loading would
    # turn a data gap into a silent strategy change. It is reported
    # instead, loudly, because it should not last.
    if verdict["regime"] == "UNKNOWN":
        check["pass"] = True
        check["reason"] = verdict["reason"]
        return {"pass": True, "regime": verdict, "check": check}

    allowed = verdict.get("direction")

    if allowed is None:
        # RANGING: no bias either way from this gate.
        check["pass"] = True
        return {"pass": True, "regime": verdict, "check": check}

    if direction == allowed:
        check["pass"] = True
        return {"pass": True, "regime": verdict, "check": check}

    check["pass"] = False
    check["reason"] = (
        "%s, and this is a %s. A %s here is trading against the "
        "higher-timeframe structure. %s"
        % (verdict["reason"].split(".")[0], verdict["regime"], direction,
           verdict["reason"])
    )

    return {"pass": False, "regime": verdict, "check": check,
            "blocking_rule": "REGIME"}

