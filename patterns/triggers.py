"""
ATR-relative candlestick trigger patterns (Item E, preregistered).

The legacy patterns/ engine detects shapes by body/wick shares of
the candle's own range. These detectors add the preregistered
Track B rules: the same shapes measured against ATR(14) on the
same timeframe, plus the inside bar the legacy engine lacked.

  doji          body <= 0.10 x range        AND range >= 0.5 x ATR
  hammer        lower wick >= 2 x body,
                upper wick <= 0.5 x body,   AND range >= 0.5 x ATR
  shooting star mirrored hammer
  pin bar       dominant wick >= 60% of range, body <= 40% of
                range,                      AND range >= 0.5 x ATR
  engulfing     body fully engulfs the prior opposite body,
                                        AND range >= 0.8 x ATR
  inside bar    high < prior high AND low > prior low (strict)

Emitted patterns carry {"name", "bias", "trigger": True,
"range_atr"}. A pattern is only a TRIGGER for confluence scoring
when it also sits at a scored key level in the higher-timeframe
trend direction - that gating lives in analysis.view, not here:
detection stays factual, scoring stays contextual.
"""


def _parts(bar):
    open_ = float(bar["open"])
    high = float(bar["high"])
    low = float(bar["low"])
    close = float(bar["close"])
    body = abs(close - open_)
    upper = high - max(open_, close)
    lower = min(open_, close) - low
    return open_, high, low, close, body, upper, lower, high - low


def detect_trigger_patterns(candles, index=-1, atr_value=None):
    """Preregistered ATR-relative patterns on one bar (default last)."""
    if not candles or len(candles) < 15:
        return []

    if index < 0:
        index = len(candles) + index

    if index < 1 or index >= len(candles):
        return []

    if atr_value is None:
        from indicators import atr as _atr

        series = _atr(candles, 14)
        atr_value = series[index] if index < len(series) else None

    if not atr_value or float(atr_value) <= 0:
        return []

    atr_value = float(atr_value)
    bar = candles[index]
    prev = candles[index - 1]
    _o, _h, _l, _c, body, upper, lower, rng = _parts(bar)

    if rng <= 0:
        return []

    range_atr = rng / atr_value
    out = []

    def emit(name, bias):
        out.append({
            "name": name, "bias": bias, "category": "TRIGGER",
            "trigger": True, "range_atr": round(range_atr, 3),
        })

    if body <= 0.10 * rng and range_atr >= 0.5:
        emit("DOJI", "NEUTRAL")

    if body > 0 and lower >= 2 * body and upper <= 0.5 * body \
            and range_atr >= 0.5:
        emit("HAMMER", "BULLISH")

    if body > 0 and upper >= 2 * body and lower <= 0.5 * body \
            and range_atr >= 0.5:
        emit("SHOOTING STAR", "BEARISH")

    if body <= 0.40 * rng and range_atr >= 0.5:
        if lower >= 0.60 * rng:
            emit("PIN BAR", "BULLISH")
        elif upper >= 0.60 * rng:
            emit("PIN BAR", "BEARISH")

    # Engulfing: opposite-colour prior bar, body fully covered.
    p_open, _ph, _pl, p_close, p_body, _pu, _plw, _pr = _parts(prev)
    engulfed = body >= p_body and min(_o, _c) <= min(p_open, p_close) \
        and max(_o, _c) >= max(p_open, p_close)
    if range_atr >= 0.8 and engulfed and p_body > 0:
        if _c > _o and p_close < p_open:
            emit("ENGULFING", "BULLISH")
        elif _c < _o and p_close > p_open:
            emit("ENGULFING", "BEARISH")

    if float(bar["high"]) < float(prev["high"]) \
            and float(bar["low"]) > float(prev["low"]):
        emit("INSIDE BAR", "NEUTRAL")

    return out
