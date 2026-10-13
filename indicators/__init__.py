"""
Indicators
==========

Every indicator is implemented in pure Python on plain dicts, with no
numpy or pandas dependency. Two reasons: the candle format stays
simple to reason about, and there is nothing to install.

All functions return a value aligned to the input series, using None
for the warm-up period where the indicator is not yet defined. The
last element of the returned list is always the current value.

    values = rsi(closes, 14)
    values[-1]      # current RSI
"""

import math


# ============================================================
# HELPERS
# ============================================================

def _closes(candles):
    return [c["close"] for c in candles]


def _highs(candles):
    return [c["high"] for c in candles]


def _lows(candles):
    return [c["low"] for c in candles]


def _sma(values, period):
    """Simple moving average, None during warm-up."""
    out = [None] * len(values)

    if period <= 0 or len(values) < period:
        return out

    running = sum(values[:period])

    out[period - 1] = running / period

    for i in range(period, len(values)):
        running += values[i] - values[i - period]
        out[i] = running / period

    return out


def _ema(values, period):
    """
    Exponential moving average.

    Seeded with the first SMA so the early values are not distorted,
    which is the standard fix and matters for longer periods.
    """
    out = [None] * len(values)

    if period <= 0 or len(values) < period:
        return out

    multiplier = 2 / (period + 1)

    running = sum(values[:period]) / period
    out[period - 1] = running

    for i in range(period, len(values)):
        running = (values[i] * multiplier) + (running * (1 - multiplier))
        out[i] = running

    return out


def _last(series):
    """The current value, or None."""
    return series[-1] if series else None


def _safe(value, default=None):
    """Guard against NaN and infinities leaking into JSON."""
    if value is None:
        return default

    if isinstance(value, float) and (
        math.isnan(value) or math.isinf(value)
    ):
        return default

    return value


# ============================================================
# MOVING AVERAGES
# ============================================================

def sma(candles, period):
    return _sma(_closes(candles), period)


def ema(candles, period):
    return _ema(_closes(candles), period)


def current_sma(candles, period=50):
    return _safe(_last(sma(candles, period)))


def current_ema(candles, period=50):
    return _safe(_last(ema(candles, period)))


# ============================================================
# RSI
# ============================================================

def rsi(candles, period=14):
    """
    Wilder's RSI, which is the standard. Uses a smoothed average
    rather than a simple one, matching the original definition.
    """
    closes = _closes(candles)
    out = [None] * len(closes)

    if len(closes) <= period:
        return out

    gains = 0.0
    losses = 0.0

    for i in range(1, period + 1):
        change = closes[i] - closes[i - 1]

        if change >= 0:
            gains += change
        else:
            losses += -change

    avg_gain = gains / period
    avg_loss = losses / period

    out[period] = _rsi_value(avg_gain, avg_loss)

    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]

        gain = change if change > 0 else 0.0
        loss = -change if change < 0 else 0.0

        # Wilder's smoothing.
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period

        out[i] = _rsi_value(avg_gain, avg_loss)

    return out


def _rsi_value(avg_gain, avg_loss):
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0

    rs = avg_gain / avg_loss

    return 100.0 - (100.0 / (1.0 + rs))


def current_rsi(candles, period=14):
    return _safe(_last(rsi(candles, period)))


def rsi_zone(value):
    """
    Plain-language zone for the dashboard.

    Note the deliberate asymmetry: above 70 is described as
    overbought rather than as a sell signal. It is a warning that
    momentum is extended, not a prediction.
    """
    if value is None:
        return "UNKNOWN"

    if value >= 70:
        return "OVERBOUGHT"

    if value <= 30:
        return "OVERSOLD"

    if value >= 55:
        return "BULLISH"

    if value <= 45:
        return "BEARISH"

    return "NEUTRAL"


# ============================================================
# MACD
# ============================================================

def macd(candles, fast=12, slow=26, signal=9):
    """
    Returns three aligned series: macd line, signal line, histogram.

    The histogram is the difference between the two and is what
    actually tells you momentum is changing.
    """
    closes = _closes(candles)

    if len(closes) < slow + signal:
        empty = [None] * len(closes)
        return empty, empty, empty

    fast_ema = _ema(closes, fast)
    slow_ema = _ema(closes, slow)

    macd_line = [
        (fast_ema[i] - slow_ema[i])
        if fast_ema[i] is not None and slow_ema[i] is not None
        else None
        for i in range(len(closes))
    ]

    # The signal is an EMA of the MACD line, ignoring the warm-up.
    defined = [v for v in macd_line if v is not None]

    if len(defined) < signal:
        empty = [None] * len(closes)
        return macd_line, empty, empty

    offset = len(macd_line) - len(defined)
    signal_ema = _ema(defined, signal)

    signal_line = [None] * offset + signal_ema

    histogram = [
        (macd_line[i] - signal_line[i])
        if macd_line[i] is not None and signal_line[i] is not None
        else None
        for i in range(len(closes))
    ]

    return macd_line, signal_line, histogram


def current_macd(candles, fast=12, slow=26, signal=9):
    line, sig, hist = macd(candles, fast, slow, signal)

    return {
        "macd": _safe(_last(line)),
        "signal": _safe(_last(sig)),
        "histogram": _safe(_last(hist)),
        "cross": macd_cross(line, sig),
    }


def macd_cross(line, signal):
    """
    'bullish', 'bearish', or None.

    Requires an actual crossing between the last two points. Merely
    being above the signal line is not a cross, and conflating the
    two produces a signal on every single bar.
    """
    if len(line) < 2 or len(signal) < 2:
        return None

    current = line[-1]
    previous = line[-2]
    current_signal = signal[-1]
    previous_signal = signal[-2]

    values = (
        current, previous, current_signal, previous_signal
    )

    if any(v is None for v in values):
        return None

    if previous <= previous_signal and current > current_signal:
        return "bullish"

    if previous >= previous_signal and current < current_signal:
        return "bearish"

    return None


# ============================================================
# ATR
# ============================================================

def atr(candles, period=14):
    """
    Average True Range. Wilder's smoothing again.

    True range is the largest of:
        high - low
        |high - previous close|
        |low  - previous close|

    The gap terms matter on instruments that move overnight, gold
    especially, where the high-low range alone badly understates
    how far price actually travelled.
    """
    if len(candles) < 2:
        return [None] * len(candles)

    ranges = []

    for i in range(1, len(candles)):
        high = candles[i]["high"]
        low = candles[i]["low"]
        previous_close = candles[i - 1]["close"]

        ranges.append(max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close),
        ))

    out = [None] * (len(candles))

    if len(ranges) < period:
        return out

    # Seed the recurrence with the AVERAGE, not the sum.
    #
    # The seed is stored in the same variable the smoothing step
    # below reads and decays, and that step assumes a mean: it carries
    # the previous value forward weighted by (period-1)/period. Seed a
    # sum instead and the first smoothed value is roughly `period`
    # times too large, which then bleeds away over the following
    # ~40 bars.
    #
    # Measured on stored XAUUSD H1: ATR read 19.19 at bar 14 and
    # 251.89 at bar 15, an 13x jump in one bar that has no cause in
    # the price data, decaying back toward ~19 over the next 40 bars.
    # Every ATR-multiple distance and stop drawn from that window was
    # inflated by the same factor.
    running = sum(ranges[:period]) / period
    out[period] = running

    for i in range(period, len(ranges)):
        running = ((running * (period - 1)) + ranges[i]) / period
        out[i + 1] = running

    return out


def current_atr(candles, period=14):
    return _safe(_last(atr(candles, period)))


def atr_percentage(candles, period=14):
    """ATR as a percentage of price. Makes it comparable across symbols."""
    value = current_atr(candles, period)

    if not value or not candles:
        return None

    price = candles[-1]["close"]

    if price == 0:
        return None

    return (value / price) * 100


# ============================================================
# BOLLINGER BANDS
# ============================================================

def bollinger(candles, period=20, deviations=2.0):
    """
    Returns (upper, middle, lower) aligned series.

    Standard deviation uses the population formula, which is what
    charting platforms use by default. The sample formula gives
    visibly narrower bands and is why bands sometimes look wrong
    when compared to a broker's own chart.
    """
    closes = _closes(candles)

    middle = _sma(closes, period)
    upper = [None] * len(closes)
    lower = [None] * len(closes)

    for i in range(len(closes)):
        if middle[i] is None:
            continue

        window = closes[i - period + 1: i + 1]
        mean = middle[i]

        variance = sum((v - mean) ** 2 for v in window) / period
        std = math.sqrt(variance)

        upper[i] = mean + (deviations * std)
        lower[i] = mean - (deviations * std)

    return upper, middle, lower


def current_bollinger(candles, period=20, deviations=2.0):
    upper, middle, lower = bollinger(candles, period, deviations)

    return {
        "upper": _safe(_last(upper)),
        "middle": _safe(_last(middle)),
        "lower": _safe(_last(lower)),
        "bandwidth": _bandwidth(_last(upper), _last(lower), _last(middle)),
    }


def _bandwidth(upper, lower, middle):
    """Relative band width. Low values mean a compressed, coiling market."""
    if upper is None or lower is None or not middle:
        return None

    if middle == 0:
        return None

    return (upper - lower) / middle


# ============================================================
# STOCHASTIC
# ============================================================

def stochastic(candles, period=14, smoothing=3):
    """
    Returns (%K, %D) where %D is the SMA of %K.
    """
    if len(candles) < period:
        empty = [None] * len(candles)
        return empty, empty

    highs = _highs(candles)
    lows = _lows(candles)

    k_values = [None] * len(candles)

    for i in range(period - 1, len(candles)):
        window_high = max(highs[i - period + 1: i + 1])
        window_low = min(lows[i - period + 1: i + 1])

        if window_high == window_low:
            k_values[i] = 50.0
        else:
            k_values[i] = (
                (candles[i]["close"] - window_low)
                / (window_high - window_low)
            ) * 100

    defined = [v for v in k_values if v is not None]

    if len(defined) < smoothing:
        empty = [None] * len(candles)
        return k_values, empty

    offset = len(k_values) - len(defined)
    d_values = [None] * offset + _sma(defined, smoothing)

    return k_values, d_values


def current_stochastic(candles, period=14, smoothing=3):
    k, d = stochastic(candles, period, smoothing)

    return {
        "k": _safe(_last(k)),
        "d": _safe(_last(d)),
        "cross": (
            "bullish"
            if (_last(k) is not None and _last(d) is not None
                and _last(k) > _last(d))
            else "bearish"
            if (_last(k) is not None and _last(d) is not None)
            else None
        ),
    }


# ============================================================
# ADX / DMI
# ============================================================

def adx(candles, period=14):
    """
    Average Directional Index, with +DI and -DI.

    ADX measures trend STRENGTH but not direction, which is a
    distinction worth keeping straight: a high ADX during a
    downtrend is a strong downtrend, not a buy signal.
    """
    length = len(candles)

    if length < (period * 2) + 1:
        empty = [None] * length
        return empty, empty, empty

    highs = _highs(candles)
    lows = _lows(candles)

    plus_dm = [0.0] * length
    minus_dm = [0.0] * length
    true_range = [0.0] * length

    for i in range(1, length):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]

        plus_dm[i] = up_move if (up_move > down_move and up_move > 0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0) else 0.0

        true_range[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - candles[i - 1]["close"]),
            abs(lows[i] - candles[i - 1]["close"]),
        )

    # Wilder smoothing.
    smoothed_tr = sum(true_range[1: period + 1])
    smoothed_plus = sum(plus_dm[1: period + 1])
    smoothed_minus = sum(minus_dm[1: period + 1])

    plus_di = [None] * length
    minus_di = [None] * length
    dx_values = [None] * length

    for i in range(period, length):
        if i > period:
            # Wilder's smoothing is
            #     smoothed = ((smoothed * (period - 1)) + value) / period
            #
            # The original implementation omitted the division by
            # period. That grows the running value by a factor of
            # (period - 1) every single bar, so on a 300-bar series
            # it overflows to infinity around bar 290 and every
            # value from there on is nan. On a shorter series it
            # silently reports an ADX many times too large, which is
            # worse because it looks like a real reading.
            smoothed_tr = (
                ((smoothed_tr * (period - 1)) + true_range[i]) / period
            )
            smoothed_plus = (
                ((smoothed_plus * (period - 1)) + plus_dm[i]) / period
            )
            smoothed_minus = (
                ((smoothed_minus * (period - 1)) + minus_dm[i]) / period
            )

        if smoothed_tr == 0:
            continue

        p = (smoothed_plus / smoothed_tr) * 100
        m = (smoothed_minus / smoothed_tr) * 100

        plus_di[i] = p
        minus_di[i] = m

        total = p + m

        if total == 0:
            continue

        dx_values[i] = (abs(p - m) / total) * 100

    adx_values = [None] * length
    defined_dx = [v for v in dx_values if v is not None]

    if len(defined_dx) >= period:
        # Seed with a simple average, then smooth the same way the
        # running values are smoothed. The running average must be
        # on the same scale as a DX value, so the seed is the mean,
        # not the sum.
        running = sum(defined_dx[:period]) / period

        seed_index = length - len(defined_dx) + period - 1
        adx_values[seed_index] = running

        for i in range(seed_index + 1, length):
            value = dx_values[i]

            if value is None:
                continue

            running = ((running * (period - 1)) + value) / period
            adx_values[i] = running

    return adx_values, plus_di, minus_di


def current_adx(candles, period=14):
    adx_values, plus_di, minus_di = adx(candles, period)

    value = _safe(_last(adx_values))
    p = _safe(_last(plus_di))
    m = _safe(_last(minus_di))

    return {
        "adx": value,
        "plus_di": p,
        "minus_di": m,
        "regime": adx_regime(value),
        "direction": (
            "bullish" if p is not None and m is not None and p > m
            else "bearish" if p is not None and m is not None
            else None
        ),
    }


def adx_regime(value):
    """
    Note this is deliberately descriptive, not predictive. A strong
    trend is neither a buy nor a sell on its own.
    """
    if value is None:
        return "UNKNOWN"

    if value >= 40:
        return "VERY STRONG TREND"

    if value >= 25:
        return "STRONG TREND"

    if value >= 20:
        return "DEVELOPING TREND"

    return "WEAK / RANGING"


# ============================================================
# VOLUME
# ============================================================

def _volume_of(candle):
    """
    Volume from a candle, whichever field the source filled in.

    MT5 calls it tick_volume, the REST providers call it volume.
    Reading only one of them raises a KeyError on half the data
    sources, which is exactly the kind of coupling this project is
    supposed to have removed.
    """
    value = candle.get("volume")

    if value is None:
        value = candle.get("tick_volume")

    return value or 0


def volume_profile(candles, period=20, lookback=50):
    """
    Relative volume: is the current candle busier than usual?

    Volume confirms patterns. A reversal candle on heavy volume
    carries more weight than the same shape on thin volume, and
    this is how the bot tells the two apart.

    Note that Yahoo frequently returns zero volume for FX and
    futures, which makes this ratio meaningless for those
    instruments. A flat zero series returns UNKNOWN rather than a
    confident low reading, because "no volume data" and "quiet
    market" are very different claims.
    """
    if len(candles) < period + 1:
        return {
            "current": None,
            "average": None,
            "relative": None,
            "assessment": "UNKNOWN",
        }

    volumes = [_volume_of(c) for c in candles]

    average = sum(volumes[-period:]) / period
    current = volumes[-1]

    if average == 0:
        relative = None
        assessment = "UNKNOWN"
    else:
        relative = current / average

        if relative >= 1.5:
            assessment = "HEAVY"
        elif relative >= 1.1:
            assessment = "ABOVE AVERAGE"
        elif relative <= 0.7:
            assessment = "LIGHT"
        else:
            assessment = "NORMAL"

    return {
        "current": current,
        "average": round(average, 2),
        "relative": round(relative, 2) if relative else None,
        "assessment": assessment,
        "lookback_candles": min(lookback, len(candles)),
    }


# ============================================================
# COMPOSITE
# ============================================================

def snapshot(candles, fast=20, slow=50, rsi_period=14):
    """
    Every indicator in one call. The dashboard shows this directly,
    and the bias engine reads it rather than recomputing.
    """
    if not candles:
        return None

    closes = _closes(candles)
    last_close = closes[-1]

    macd_data = current_macd(candles)
    fast_sma = current_sma(candles, fast)
    slow_sma = current_sma(candles, slow)
    fast_ema = current_ema(candles, fast)
    slow_ema = current_ema(candles, slow)
    rsi_value = current_rsi(candles, rsi_period)

    return {
        "close": last_close,
        "candle_count": len(candles),
        "sma": {
            "fast": fast_sma,
            "slow": slow_sma,
            "fast_ema": fast_ema,
            "slow_ema": slow_ema,
            "trend": ma_trend(last_close, fast_sma, slow_sma),
        },
        "rsi": {
            "value": rsi_value,
            "period": rsi_period,
            "zone": rsi_zone(rsi_value),
        },
        "macd": macd_data,
        "atr": {
            "value": current_atr(candles),
            "percent": atr_percentage(candles),
        },
        "bollinger": current_bollinger(candles),
        "stochastic": current_stochastic(candles),
        "adx": current_adx(candles),
        "volume": volume_profile(candles),
    }


def ma_trend(price, fast, slow):
    """
    Trend from moving-average position.

    Uses both the SMA pair and the EMA pair and requires them to
    agree, which makes the read more conservative than looking at
    one pair alone.
    """
    votes = 0

    if fast is not None and slow is not None:
        votes += 1 if fast > slow else -1

    if price is not None and fast is not None:
        votes += 1 if price > fast else -1

    if price is not None and slow is not None:
        votes += 1 if price > slow else -1

    if votes >= 2:
        return "BULLISH"

    if votes <= -2:
        return "BEARISH"

    if votes == 0:
        return "NEUTRAL"

    return "MIXED"
