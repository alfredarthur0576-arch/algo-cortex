"""
Signal feed - indicators
========================

EMA, ATR and confirmed swing pivots in plain Python.

The feed is an observer, not part of the trading engine. Keeping these
calculations here means the feed can be read and replayed without
importing the scanner, the risk engine or the execution layer.
"""


def ema(values, period):
    """
    Exponential moving average, with None until the seed is available.

    The seed is a simple average of the first `period` values, which is
    the convention the 120-day replay used. A different seed changes the
    first few hundred values and nothing else worth arguing about.
    """
    out = [None] * len(values)

    if period <= 0 or len(values) < period:
        return out

    seed = sum(values[:period]) / float(period)
    out[period - 1] = seed

    k = 2.0 / (period + 1.0)

    for i in range(period, len(values)):
        seed = values[i] * k + seed * (1.0 - k)
        out[i] = seed

    return out


def atr(bars, period=14):
    """
    Wilder's average true range over OHLC bars.

    Index `period` is the first value, matching the replay script. A
    None entry means there were not enough bars to compute it.
    """
    out = [None] * len(bars)

    if len(bars) < period + 1:
        return out

    true_ranges = []

    for i in range(1, len(bars)):
        high = float(bars[i]["high"])
        low = float(bars[i]["low"])
        previous_close = float(bars[i - 1]["close"])

        true_ranges.append(max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close),
        ))

    if len(true_ranges) < period:
        return out

    previous = sum(true_ranges[:period]) / float(period)
    out[period] = previous

    for i in range(period + 1, len(bars)):
        previous = (previous * (period - 1) + true_ranges[i - 1]) / period
        out[i] = previous

    return out


def pivots(bars, left=3, right=3, bar_seconds=3600):
    """
    Confirmed swing highs and lows.

    A pivot at bar j is only known after `right` more bars have closed,
    so its confirmation time is the close of bar j + right. A feed that
    used the pivot before it was confirmed would be reading the future.

    Returns dicts with:
        time    epoch seconds when the pivot became knowable
        price   the swing high or low
        kind    "resistance" or "support"
    """
    out = []

    if len(bars) < left + right + 1:
        return out

    for j in range(left, len(bars) - right):
        window = bars[j - left:j + right + 1]
        high = float(bars[j]["high"])
        low = float(bars[j]["low"])

        if high >= max(float(b["high"]) for b in window):
            out.append({
                "time": int(bars[j + right]["time"]) + int(bar_seconds),
                "price": high,
                "kind": "resistance",
            })

        if low <= min(float(b["low"]) for b in window):
            out.append({
                "time": int(bars[j + right]["time"]) + int(bar_seconds),
                "price": low,
                "kind": "support",
            })

    out.sort(key=lambda pivot: pivot["time"])
    return out
